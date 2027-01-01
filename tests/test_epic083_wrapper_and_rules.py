"""Regression tests for EPIC_083_FIX S1-04-01 (C-06 wrapper parity, C-01 Claude 40k budget & warnings, C-09 profile alignment)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (FRAMEWORK, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_rules_lint  # noqa: E402
import install as install_mod  # noqa: E402
import install_plugin  # noqa: E402


_BARE_EPIC_CMD_RE = re.compile(r"python3\s+cns/epic\.py\s+[a-z][a-z0-9_-]*")


def _make_fake_cns_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    bin_dir = home / ".cns" / "bin"
    bin_dir.mkdir(parents=True)
    cli = bin_dir / "cns"
    cli.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    cli.chmod(0o755)
    return home


def test_c06_no_bare_python3_cns_epic_invocations_in_plugins_and_instructions() -> None:
    scan_dirs = [
        ROOT / "plugins" / "agent-plugin" / "skills",
        ROOT / "plugins" / "antigravity-swarmcns" / "skills",
        ROOT / "plugins" / "claude-swarmcns" / "skills",
        ROOT / "plugins" / "claude-swarmcns" / "commands",
        ROOT / ".agents" / "skills",
    ]
    offenders: list[str] = []
    checked = 0
    for d in scan_dirs:
        for md in sorted(d.rglob("*.md")):
            checked += 1
            txt = md.read_text(encoding="utf-8")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                if _BARE_EPIC_CMD_RE.search(line):
                    offenders.append(f"{md.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert checked >= 50
    assert not offenders, "Bare python3 cns/epic.py invocations found:\n" + "\n".join(offenders)

    for inst_rel in (
        "instructions/GET_STARTED_PROMPT.md",
        "instructions/ADOPT_EXISTING_REPO_PROMPT.md",
        "instructions/CNS_AGENT_RULES.md",
    ):
        txt = (ROOT / inst_rel).read_text(encoding="utf-8")
        hits = [
            f"{inst_rel}:{lineno}: {line.strip()}"
            for lineno, line in enumerate(txt.splitlines(), start=1)
            if _BARE_EPIC_CMD_RE.search(line)
        ]
        assert not hits, "\n".join(hits)


def test_c06_updated_skills_document_canonical_resolution_and_keep_mirrors_identical() -> None:
    for rel_dir in (
        "plugins/claude-swarmcns/commands",
        "plugins/agent-plugin/skills",
        "plugins/antigravity-swarmcns/skills",
    ):
        for md in sorted((ROOT / rel_dir).rglob("*.md")):
            txt = md.read_text(encoding="utf-8")
            if "python3 cns/epic.py" in txt:
                assert "tool_path" in txt, md
                assert ("~/.cns/bin/cns" in txt or "installed `cns` CLI" in txt), md

    mirror_groups = {
        "cns-workflow": [
            ".agents/skills/cns-workflow/SKILL.md",
            "plugins/agent-plugin/skills/cns-workflow/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-workflow/SKILL.md",
            "plugins/claude-swarmcns/skills/cns-workflow/SKILL.md",
        ],
        "cns-govern": [
            ".agents/skills/cns-govern/SKILL.md",
            "plugins/agent-plugin/skills/cns-govern/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-govern/SKILL.md",
        ],
        "cns-recap": [
            ".agents/skills/cns-recap/SKILL.md",
            "plugins/agent-plugin/skills/cns-recap/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-recap/SKILL.md",
            "plugins/claude-swarmcns/skills/cns-recap/SKILL.md",
        ],
    }
    for group_name, rel_paths in mirror_groups.items():
        digests = {hashlib.sha256((ROOT / r).read_bytes()).hexdigest() for r in rel_paths}
        assert len(digests) == 1, f"Mirror drift in {group_name}: {rel_paths}"

    agent_skills = ROOT / "plugins" / "agent-plugin" / "skills"
    ag_skills = ROOT / "plugins" / "antigravity-swarmcns" / "skills"
    for src in sorted(agent_skills.rglob("SKILL.md")):
        rel = src.relative_to(agent_skills)
        dst = ag_skills / rel
        assert dst.is_file(), f"Missing mirror {dst}"
        assert src.read_bytes() == dst.read_bytes(), f"Mirror drift for {rel}"


def test_c01_claude_budget_counts_agents_md_when_claude_md_is_absent(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    # Over 40,000 chars in AGENTS.md with NO CLAUDE.md
    over_repo = tmp_path / "over_repo"
    over_repo.mkdir()
    (over_repo / "AGENTS.md").write_text("a" * 41_000, encoding="utf-8")

    b_rep = cns_rules_lint.check_cross_ide_rule_budgets(
        over_repo, home_dir=fake_home, include_global=True, client="claude"
    )
    cl = b_rep["budgets"]["claude"]
    assert "AGENTS.md" in cl["files"]
    assert cl["combined_chars"] == 41_000
    assert cl["shadows_agents_md"] is False
    assert cl["over_budget"] is True
    assert cl["ok"] is False
    cl_findings = [f for f in b_rep["findings"] if f.client == "claude" and f.code == "RL-08"]
    assert len(cl_findings) == 1
    assert cl_findings[0].file == "AGENTS.md"

    # Under 40,000 chars in AGENTS.md with NO CLAUDE.md
    ok_repo = tmp_path / "ok_repo"
    ok_repo.mkdir()
    (ok_repo / "AGENTS.md").write_text("# Shared Rules\nKeep it lean.\n", encoding="utf-8")
    b_ok = cns_rules_lint.check_cross_ide_rule_budgets(
        ok_repo, home_dir=fake_home, include_global=True, client="claude"
    )
    assert "AGENTS.md" in b_ok["budgets"]["claude"]["files"]
    assert b_ok["budgets"]["claude"]["over_budget"] is False
    assert b_ok["budgets"]["claude"]["ok"] is True


def test_c01_check_rules_emits_warning_severity_when_claude_md_omits_agents_import(tmp_path: Path) -> None:
    repo = tmp_path / "shadow_repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Shared Rules\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Claude Only\n", encoding="utf-8")

    rep = cns_rules_lint.lint_repo_rules(repo)
    shadow = [f for f in rep["findings"] if "shadows repository AGENTS.md" in f["summary"]]
    assert len(shadow) == 1
    assert shadow[0]["code"] == "RL-09"
    assert shadow[0]["severity"] == "warning"
    assert shadow[0]["client"] == "claude"
    assert shadow[0]["file"] == "CLAUDE.md"

    nested_repo = tmp_path / "nested_shadow_repo"
    (nested_repo / ".claude").mkdir(parents=True)
    (nested_repo / "AGENTS.md").write_text("# Shared Rules\n", encoding="utf-8")
    (nested_repo / ".claude" / "CLAUDE.md").write_text("# Nested Claude Only\n", encoding="utf-8")
    nested_rep = cns_rules_lint.lint_repo_rules(nested_repo)
    nested_shadow = [f for f in nested_rep["findings"] if "shadows repository AGENTS.md" in f["summary"]]
    assert len(nested_shadow) == 1
    assert nested_shadow[0]["severity"] == "warning"
    assert nested_shadow[0]["file"] == ".claude/CLAUDE.md"


def test_c01_install_plugin_and_install_py_warn_on_claude_md_without_agents_import(tmp_path: Path) -> None:
    fake_home = _make_fake_cns_home(tmp_path)
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Shared Rules\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Local Claude Rules\n", encoding="utf-8")

    prefix = fake_home / ".claude"
    res = install_plugin.install_plugin(
        "claude",
        prefix=prefix,
        cns_home=fake_home / ".cns",
        repo_root=repo,
    )
    assert res["ok"] is True
    assert any("@AGENTS.md" in w for w in res["warnings"])

    cli_prefix = fake_home / ".claude_cli"
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "install_plugin.py"),
            "--target",
            "claude",
            "--prefix",
            str(cli_prefix),
            "--cns-home",
            str(fake_home / ".cns"),
            "--repo",
            str(repo),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.count("@AGENTS.md' on line 1") == 1
    assert "WARNING:" in proc.stdout

    # install.py helper & fresh CLI install emit warning without @AGENTS.md, none with @AGENTS.md
    warn = install_mod._claude_agents_shadow_warning(repo)
    assert warn is not None and "@AGENTS.md" in warn

    inst_repo = tmp_path / "inst_proj"
    inst_repo.mkdir()
    (inst_repo / "AGENTS.md").write_text("# Shared Rules\n", encoding="utf-8")
    (inst_repo / "CLAUDE.md").write_text("# Local Claude Rules\n", encoding="utf-8")
    iproc = subprocess.run(
        [sys.executable, str(SCRIPTS / "install.py"), "--destination", str(inst_repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert iproc.returncode == 0, iproc.stdout + iproc.stderr
    assert "WARNING: CLAUDE.md exists alongside AGENTS.md without '@AGENTS.md'" in iproc.stdout

    # Clean repo with @AGENTS.md emits no warning
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n\n# Local Claude Rules\n", encoding="utf-8")
    assert install_mod._claude_agents_shadow_warning(repo) is None
    assert install_plugin._claude_agents_shadow_warning(repo) is None


def test_c09_install_plugin_profile_guidance_matches_generated_snippet(tmp_path: Path) -> None:
    fake_home = _make_fake_cns_home(tmp_path)
    repo = tmp_path / "proj"
    repo.mkdir()

    # Repo-scoped default -> snippet and printed command both use readonly
    prefix_repo = tmp_path / "claude_repo"
    res_repo = install_plugin.install_plugin(
        "claude", prefix=prefix_repo, cns_home=fake_home / ".cns", repo_root=repo
    )
    snip_repo = json.loads((prefix_repo / "cns-mcp.snippet.json").read_text(encoding="utf-8"))
    args_repo = snip_repo["mcpServers"]["swarmcns"]["args"]
    assert args_repo[args_repo.index("--profile") + 1] == "readonly"
    steps_repo = "\n".join(res_repo["next_steps"])
    assert "--profile readonly" in steps_repo
    assert "--profile core" in steps_repo

    # Explicit --profile core -> snippet and printed command both use core
    prefix_core = tmp_path / "claude_core"
    res_core = install_plugin.install_plugin(
        "claude", prefix=prefix_core, cns_home=fake_home / ".cns", repo_root=repo, profile="core"
    )
    snip_core = json.loads((prefix_core / "cns-mcp.snippet.json").read_text(encoding="utf-8"))
    args_core = snip_core["mcpServers"]["swarmcns"]["args"]
    assert args_core[args_core.index("--profile") + 1] == "core"
    assert "--profile core" in "\n".join(res_core["next_steps"])

    # Non-repo default -> printed command matches the snippet's actual profile ('cos'), never contradicting it
    prefix_global = tmp_path / "claude_global"
    res_global = install_plugin.install_plugin(
        "claude", prefix=prefix_global, cns_home=fake_home / ".cns"
    )
    snip_global = json.loads((prefix_global / "cns-mcp.snippet.json").read_text(encoding="utf-8"))
    args_global = snip_global["mcpServers"]["cns"]["args"]
    snip_prof = args_global[args_global.index("--profile") + 1]
    assert f"--profile {snip_prof}" in "\n".join(res_global["next_steps"])
