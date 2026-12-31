"""Tests for SwarmCNS v2.14.0 unhobbling diet, RL-12, skills bloat audit, and 1-call ship-check."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_cloud_brief  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_skills  # noqa: E402
import epic as epic_mod  # noqa: E402


WORKFLOW_MIRRORS: tuple[Path, ...] = (
    ROOT / ".agents" / "skills" / "cns-workflow" / "SKILL.md",
    ROOT / "plugins" / "antigravity-swarmcns" / "skills" / "cns-workflow" / "SKILL.md",
    ROOT / "plugins" / "claude-swarmcns" / "skills" / "cns-workflow" / "SKILL.md",
    ROOT / "plugins" / "agent-plugin" / "skills" / "cns-workflow" / "SKILL.md",
)

SHIP_MIRRORS: tuple[Path, ...] = (
    ROOT / "plugins" / "antigravity-swarmcns" / "skills" / "cns-ship" / "SKILL.md",
    ROOT / "plugins" / "agent-plugin" / "skills" / "cns-ship" / "SKILL.md",
)


def _init_clean_ship_repo(tmp_path: Path) -> tuple[Path, Path]:
    import subprocess

    repo = tmp_path / "ship_repo"
    repo.mkdir()
    (repo / ".gitignore").write_text(
        ".cns-local/\n.cns-board/\n.cns-site/\n.cns-chat/\n**/.cns.lock\n",
        encoding="utf-8",
    )
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: ship-test\n"
        "approval_authority: owner\n"
        "push_policy: no_push\n"
        "privacy:\n"
        "  repo_posture: local_only\n",
        encoding="utf-8",
    )
    (repo / "AGENTS.md").write_text(
        "# Rules\n\nFollow `cns/cns_repo_config.yaml` and run `cns status`.\n",
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "hello.py").write_text("x = 1\n", encoding="utf-8")
    ep = repo / "specs" / "EPIC_001_TST"
    epic_mod.init_epic(ep, "EPIC_001_TST", "Test Epic", False, "Ship check test epic")
    epic_mod.main([
        "new", "S1-02", "--stage", "S1", "--title", "Follow-on task",
        "--epic", str(ep), "--owns-paths", "src/other.py",
        "--scope", "Follow-on task", "--acceptance", "Tests pass",
    ])
    epic_mod.main(["checkpoint", "--epic", str(ep)])
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/S1-01"], check=True, capture_output=True)
    epic_mod.main([
        "new", "S1-01", "--stage", "S1", "--title", "Update hello",
        "--epic", str(ep), "--owns-paths", "src/hello.py",
        "--scope", "Update hello value", "--acceptance", "Assertion passes",
    ])
    epic_mod.main([
        "claim", "S1-01", "--agent", "w1", "--epic", str(ep), "--owns-paths", "src/hello.py",
    ])
    (repo / "src" / "hello.py").write_text("x = 2\n", encoding="utf-8")
    epic_mod.main([
        "verify", "S1-01", "--epic", str(ep), "--agent", "w1", "--",
        sys.executable, "-c", "import sys; sys.path.insert(0, 'src'); assert __import__('hello').x == 2",
    ])
    epic_mod.main([
        "release", "S1-01", "--agent", "w1", "--status", "done", "--skeptic-by", "auditor", "--note", "ok", "--epic", str(ep),
    ])
    epic_mod.main(["checkpoint", "--epic", str(ep)])
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "S1-01: update hello"], check=True, capture_output=True)
    return repo, ep


# ---------------------------------------------------------------------------
# 1. Shipped Unhobbling Diet & Mirror Parity
# ---------------------------------------------------------------------------


def test_shipped_agents_example_and_workflow_skills_are_slim_and_mirrored() -> None:
    agents_ex = ROOT / "instructions" / "AGENTS.example.md"
    assert agents_ex.is_file()
    agents_bytes = agents_ex.read_bytes()
    assert len(agents_bytes) < 2560, f"AGENTS.example.md too large: {len(agents_bytes)}B"
    assert len(agents_bytes.decode("utf-8")) < cns_rules_lint.ALWAYS_ON_BUDGET_WARN_CHARS

    # All 4 cns-workflow mirrors must exist, stay <4.5 KB, and be byte-identical.
    wf_blobs = [p.read_bytes() for p in WORKFLOW_MIRRORS]
    for path, blob in zip(WORKFLOW_MIRRORS, wf_blobs):
        assert path.is_file(), path
        assert len(blob) < 4608, f"{path} too large: {len(blob)}B"
        assert b"ship-check --strict" in blob
    assert len(set(wf_blobs)) == 1, "cns-workflow mirrors drifted out of byte-parity"

    # Both cns-ship SKILL.md mirrors must point to 1-call ship-check and be byte-identical.
    ship_blobs = [p.read_bytes() for p in SHIP_MIRRORS]
    for path, blob in zip(SHIP_MIRRORS, ship_blobs):
        assert path.is_file(), path
        assert b"ship-check --strict --json" in blob
        assert b"gc --shipped" in blob
    assert len(set(ship_blobs)) == 1, "cns-ship mirrors drifted out of byte-parity"


def test_cloud_brief_markdown_is_calm_and_preserves_contracts() -> None:
    md = cns_cloud_brief._render_cloud_brief_markdown(
        repo_name="demo",
        epic_id="EPIC_001_TST",
        card_id="S1-01",
        title="Calm brief test",
        branch="cns/cloud/S1-01-e1",
        provider="generic",
        session_tool="codex",
        model_family="gemini",
        owns_paths=["src/app.py"],
        scope_text="Update app",
        acceptance_text="Tests pass",
        verify_cmd="pytest -q",
        require_cross_model=True,
        claim_epoch=1,
    )
    for shout in ("MANDATORY", "FORBIDDEN", "CRITICAL", "IMPORTANT", "DO NOT"):
        assert shout not in md
    assert "cns state" in md
    assert "cns checkpoint" in md
    assert "cns release --status done --skeptic-by" in md
    assert ".cns-local/" in md


# ---------------------------------------------------------------------------
# 2. RL-12 Prompt-Bloat Checks (`--audit-bloat` & `--include-shipped`)
# ---------------------------------------------------------------------------


def test_rl12a_detects_urgency_booster_count_and_density() -> None:
    # Positive: count >= 5 even in a long doc
    long_filler = " ".join(["word"] * 2200)
    many = (
        f"# Rules\n{long_filler}\n"
        "IMPORTANT rule one. CRITICAL rule two. MANDATORY rule three. "
        "FORBIDDEN action four. MUST follow five.\n"
    )
    res_count = cns_rules_lint.lint_rule_text(many, audit_bloat=True)
    assert any(f["code"] == "RL-12a" for f in res_count["findings"])

    # Positive: density > 3/1000 words with >= 2 hits
    dense = "# Rules\nAlways follow IMPORTANT steps and CRITICAL checks in this short note.\n"
    res_dense = cns_rules_lint.lint_rule_text(dense, audit_bloat=True)
    assert any(f["code"] == "RL-12a" for f in res_dense["findings"])

    # Negative: disabled when audit_bloat=False
    res_off = cns_rules_lint.lint_rule_text(dense, audit_bloat=False)
    assert not any(f["code"].startswith("RL-12") for f in res_off["findings"])

    # Valid-pass: calm declarative prose + code-fenced boosters + single hit in long doc
    clean = (
        "# Rules\n\nFollow declarative invariants and run `pytest -q`.\n\n"
        "```markdown\nCRITICAL MANDATORY FORBIDDEN IMPORTANT MUST NEVER\n```\n"
        + (" ".join(["guidance"] * 400))
        + "\nNEVER copy legacy tokens.\n"
    )
    res_clean = cns_rules_lint.lint_rule_text(clean, audit_bloat=True)
    assert not any(f["code"].startswith("RL-12") for f in res_clean["findings"])


def test_rl12b_and_rl12c_positive_negative_and_valid_pass() -> None:
    ritual = (
        "# Rules\n"
        "- Wrap your reasoning in <thinking> tags before every edit.\n"
        "- Run a mandatory self-review after every step.\n"
    )
    res_b = cns_rules_lint.lint_rule_text(ritual, audit_bloat=True)
    assert any(f["code"] == "RL-12b" for f in res_b["findings"])

    countdown = (
        "# Rules\n"
        "- Print remaining token budget on every turn.\n"
        "- You only have 4000 tokens remaining for this response.\n"
    )
    res_c = cns_rules_lint.lint_rule_text(countdown, audit_bloat=True)
    assert any(f["code"] == "RL-12c" for f in res_c["findings"])

    # Negative (prohibitive guidance forbidding anti-patterns should pass)
    prohib = (
        "# Rules\n"
        "- Never wrap your reasoning in <thinking> tags.\n"
        "- Do not print remaining token budget on every turn.\n"
    )
    res_p = cns_rules_lint.lint_rule_text(prohib, audit_bloat=True)
    assert not any(f["code"].startswith("RL-12") for f in res_p["findings"])


def test_repo_check_rules_audit_bloat_include_shipped_passes_zero_warnings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc = epic_mod.main(
        ["check-rules", "--repo", str(ROOT), "--strict", "--audit-bloat", "--include-shipped", "--json"]
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, out
    assert out["strict_ok"] is True
    assert out["counts"]["errors"] == 0
    assert out["counts"]["warnings"] == 0
    assert any(p.startswith("instructions/") for p in out["scanned_files"])


# ---------------------------------------------------------------------------
# 3. `cns skills context-bill --audit-bloat`
# ---------------------------------------------------------------------------


def test_skills_context_bill_audit_bloat_detects_body_overrun_and_mirror_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "skills_repo"
    repo.mkdir()
    s_agent = repo / ".agents" / "skills" / "cns-demo" / "SKILL.md"
    s_plugin = repo / "plugins" / "antigravity-swarmcns" / "skills" / "cns-demo" / "SKILL.md"
    s_agent.parent.mkdir(parents=True)
    s_plugin.parent.mkdir(parents=True)

    s_agent.write_text(
        "---\nname: cns-demo\ndescription: Short desc\n---\n\n" + ("a" * 9000) + "\n",
        encoding="utf-8",
    )
    s_plugin.write_text(
        "---\nname: cns-demo\ndescription: Short desc\n---\n\nDrifted copy.\n",
        encoding="utf-8",
    )

    bill = cns_skills.audit_skills_context_bill(repo, audit_bloat=True, max_body_bytes=8192)
    assert bill["budget_ok"] is False
    assert bill["bloat_ok"] is False
    assert bill["over_body_budget_count"] == 1
    assert bill["mirror_drift_count"] == 1
    assert {w["code"] for w in bill["bloat_warnings"]} == {
        "SKILL-BODY-OVER-BUDGET",
        "SKILL-MIRROR-DRIFT",
    }

    rc = epic_mod.main(
        ["skills", "context-bill", "--repo", str(repo), "--audit-bloat", "--strict", "--json"]
    )
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["mirror_drift_count"] == 1
    assert payload["over_body_budget_count"] == 1


def test_repo_skills_context_bill_audit_bloat_passes_zero_warnings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc = epic_mod.main(
        ["skills", "context-bill", "--repo", str(ROOT), "--audit-bloat", "--strict", "--json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0, payload
    assert payload["budget_ok"] is True
    assert payload["bloat_ok"] is True
    assert payload["over_body_budget_count"] == 0
    assert payload["mirror_drift_count"] == 0
    assert payload["bloat_warning_count"] == 0
    assert payload["dedup_savings_bytes"] > 0


# ---------------------------------------------------------------------------
# 4. 1-Call `cns ship-check --strict --json`
# ---------------------------------------------------------------------------


def test_ship_check_runs_all_seven_gates_and_detects_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _ep = _init_clean_ship_repo(tmp_path)

    # Clean repo passes all 7 gates in one deterministic CLI call.
    capsys.readouterr()
    rc = epic_mod.main(["ship-check", "--repo", str(repo), "--base", "main", "--head", "HEAD", "--strict", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["gate_count"] == 7
    gate_names = [g["name"] for g in payload["gates"]]
    assert gate_names == [
        "check-pr",
        "stale",
        "gc",
        "check-privacy",
        "validate",
        "check-rules",
        "board",
    ]
    assert rc == 0, payload
    assert payload["ok"] is True
    assert payload["passed_count"] == 7
    assert payload["failed_count"] == 0

    # Posting an unread high-priority directive to coordinator fails only the board gate.
    cns_board.post_message(
        repo,
        from_agent="owner",
        to="@coordinator",
        kind="directive",
        priority="high",
        message="Hold push until hotfix lands",
    )
    rc_fail = epic_mod.main(["ship-check", "--repo", str(repo), "--base", "main", "--head", "HEAD", "--strict", "--json"])
    fail_payload = json.loads(capsys.readouterr().out)
    assert rc_fail == 12
    assert fail_payload["ok"] is False
    by_name = {g["name"]: g for g in fail_payload["gates"]}
    assert by_name["board"]["ok"] is False
    assert by_name["board"]["details"]["unread_directives"] == 1
