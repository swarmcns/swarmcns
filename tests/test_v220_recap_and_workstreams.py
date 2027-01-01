"""Comprehensive unit, privacy, CLI, skill, and gate tests for EPIC_080_RCP S1-01."""

from __future__ import annotations

import argparse
import ast
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_recap  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


SKILL_PATHS: tuple[Path, ...] = (
    ROOT / ".agents" / "skills" / "cns-recap" / "SKILL.md",
    ROOT / "plugins" / "agent-plugin" / "skills" / "cns-recap" / "SKILL.md",
    ROOT / "plugins" / "antigravity-swarmcns" / "skills" / "cns-recap" / "SKILL.md",
    ROOT / "plugins" / "claude-swarmcns" / "skills" / "cns-recap" / "SKILL.md",
)

SYNTHETIC_API_KEY = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
SYNTHETIC_GH_TOKEN = "ghp_" + "9876543210abcdefghijKLMNOPQR"


def _has_network_imports(py_path: Path) -> list[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    banned = {"socket", "urllib", "http", "requests", "httpx", "aiohttp", "subprocess"}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top in banned:
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if top in banned:
                found.append(node.module)
    return found


def _make_repo(tmp_path: Path, name: str = "recap_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n", encoding="utf-8")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return repo


def _seed_epic_with_history(
    repo: Path,
    epic_id: str,
    title: str,
    *,
    rel_parent: str = "specs",
    visibility: str | None = None,
    status: str = "active",
    cards: list[dict[str, Any]] | None = None,
    decisions_md: str = "",
    state_md: str = "",
) -> Path:
    ep_dir = repo / rel_parent / epic_id
    epic_mod.init_epic(ep_dir, epic_id, title, light=True, scope=f"Deliver {title}")
    meta_dir = ep_dir / "_cns"
    epic_md_path = meta_dir / "EPIC.md"
    txt = epic_md_path.read_text(encoding="utf-8")
    extra_lines: list[str] = []
    if visibility:
        extra_lines.append(f"visibility: {visibility}")
    if status != "active":
        txt = txt.replace("status: active", f"status: {status}")
    if extra_lines:
        parts = txt.split("---", 2)
        if len(parts) == 3:
            txt = f"---{parts[1]}" + "\n".join(extra_lines) + f"\n---{parts[2]}"
    epic_md_path.write_text(txt, encoding="utf-8")

    ep = epic_mod.load_epic(ep_dir)
    for c in cards or []:
        cid = c["id"]
        epic_mod.new_card(ep, cid, c.get("title", cid), stage=c.get("stage", "S1"), scope=c.get("scope", cid))
        cpath = meta_dir / "work" / f"{cid}.md"
        ctxt = cpath.read_text(encoding="utf-8")
        parts = ctxt.split("---", 2)
        fm_lines = parts[1].strip().splitlines()
        updates = {
            "status": c.get("status", "todo"),
            "agent": c.get("agent", "null"),
            "owns_paths": json.dumps(c.get("owns_paths", [])),
            "depends_on": json.dumps(c.get("depends_on", [])),
        }
        if c.get("session_id"):
            updates["claimed_session_id"] = json.dumps(c["session_id"])
        if c.get("evidence"):
            updates["evidence"] = json.dumps(c["evidence"])
        if c.get("priority"):
            updates["priority"] = c["priority"]
        if c.get("severity"):
            updates["severity"] = c["severity"]
        if c.get("visibility"):
            updates["visibility"] = c["visibility"]
        out_fm: list[str] = []
        seen_keys: set[str] = set()
        for ln in fm_lines:
            if ":" in ln:
                k = ln.split(":", 1)[0].strip()
                if k in updates:
                    out_fm.append(f"{k}: {updates[k]}")
                    seen_keys.add(k)
                    continue
            out_fm.append(ln)
        for k, v in updates.items():
            if k not in seen_keys:
                out_fm.append(f"{k}: {v}")
        body = parts[2]
        if c.get("negative_memory"):
            body = body.rstrip() + "\n\n## Prior Attempt Summary (Do Not Repeat)\n\n" + "\n".join(
                f"- {m}" for m in c["negative_memory"]
            ) + "\n"
        cpath.write_text("---\n" + "\n".join(out_fm) + "\n---" + body, encoding="utf-8")

    if decisions_md:
        (meta_dir / "DECISIONS.md").write_text(decisions_md, encoding="utf-8")
    if state_md:
        (meta_dir / "STATE.md").write_text(state_md, encoding="utf-8")
    return ep_dir


def _write_board_files(
    repo: Path,
    *,
    presence: dict[str, Any] | None = None,
    ambient: dict[str, Any] | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> None:
    bdir = repo / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    if presence is not None:
        (bdir / "presence.json").write_text(json.dumps(presence, indent=2), encoding="utf-8")
    if ambient is not None:
        (bdir / "ambient.json").write_text(json.dumps(ambient, indent=2), encoding="utf-8")
    if messages is not None:
        (bdir / "messages.jsonl").write_text(
            "\n".join(json.dumps(m) for m in messages) + "\n",
            encoding="utf-8",
        )


def test_zero_network_and_subprocess_imports() -> None:
    assert _has_network_imports(FRAMEWORK / "cns_recap.py") == []


def test_skill_files_exist_and_are_identical() -> None:
    contents = [p.read_text(encoding="utf-8") for p in SKILL_PATHS]
    for p, txt in zip(SKILL_PATHS, contents):
        assert "name: cns-recap" in txt, f"Missing skill name in {p}"
        assert "cns recap" in txt, f"Missing CLI instruction in {p}"
        assert "cns_recap" in txt, f"Missing MCP instruction in {p}"
        assert "20" in txt, f"Missing <=20-line budget instruction in {p}"
    assert len(set(contents)) == 1, "All 4 cns-recap SKILL.md files must be identical"


def test_evaluate_recap_and_brief_gate_exhaustive_128_states() -> None:
    valid = set(cns_recap.RECAP_AND_BRIEF_GATE_DECISIONS)
    seen: set[str] = set()
    count = 0
    for can_priv, excl_priv, tgt_priv, scope_ok, crit_br, has_brief, custom_ok in itertools.product(
        [False, True], repeat=7
    ):
        count += 1
        got = cns_recap.evaluate_recap_and_brief_gate(
            can_priv, excl_priv, tgt_priv, scope_ok, crit_br, has_brief, custom_ok
        )
        assert got in valid
        seen.add(got)
        if tgt_priv and (excl_priv or not can_priv):
            assert got == "deny_private_viewer_isolation"
        elif not scope_ok:
            assert got == "deny_scope_mismatch"
        elif crit_br and not (has_brief and custom_ok):
            assert got == "require_anti_yolo_brief"
        elif crit_br:
            assert got == "allow_brief_with_guardrail"
        else:
            assert got == "allow_recap"
    assert count == 128
    assert seen == valid


def test_build_human_recap_default_budget_5_sections_and_settled_battles(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    cards = [
        {
            "id": f"S1-0{i}",
            "title": f"Task number {i} for recap verification",
            "status": "done" if i <= 2 else ("in_progress" if i == 3 else ("wait-human" if i == 4 else "todo")),
            "agent": "worker-a" if i == 3 else "null",
            "session_id": "sess-alpha" if i == 3 else None,
            "owns_paths": [f"framework/mod_{i}.py", f"tests/test_mod_{i}.py"],
            "evidence": [f"pytest-pass-sha-{i}"] if i <= 2 else [],
            "depends_on": ["S1-01"] if i == 5 else [],
            "priority": "p0" if i == 6 else "medium",
            "negative_memory": ["Approach X failed due to race condition; reverted."] if i == 3 else [],
        }
        for i in range(1, 7)
    ]
    decisions_md = """# Decisions

## D-YYYYMMDD-NN: Short title that names the decision
- **date/time (ET):** YYYY-MM-DD HH:MM

## D-20261230-01 — Adopted SQLite WAL mode
- **Status:** approved
- Avoids lock contention across local readers.

## D-20261230-02 — Rejected Redis daemon requirement
- **Status:** rejected
- Violates zero-daemon offline install guarantee.

## D-20261231-03 — Choose default compact line cap
- **Status:** pending owner
- Need confirmation between 15 and 20 lines.
"""
    _seed_epic_with_history(
        repo,
        "EPIC_010_PUB",
        "Fast Context Reload",
        cards=cards,
        decisions_md=decisions_md,
        state_md="# State\n\nBuilding compact <=20-line human recap for returning engineers.\n",
    )

    recap = cns_recap.build_human_recap(repo, epic="EPIC_010_PUB", epic_mod=epic_mod)
    assert recap["ok"] is True
    assert recap["found"] is True
    assert set(recap["sections"].keys()) == set(cns_recap.RECAP_SECTIONS)
    assert recap["line_count"] <= 20
    assert recap["text_line_count"] <= 20

    md = recap["markdown"]
    txt = recap["text"]
    assert md == cns_recap.format_human_recap_markdown(recap)
    assert txt == cns_recap.format_human_recap_text(recap)
    assert sum(1 for ln in md.splitlines() if ln.strip()) <= 20
    assert sum(1 for ln in txt.splitlines() if ln.strip()) <= 20

    for sec_num in range(1, 6):
        assert f"{sec_num}." in md
        assert f"{sec_num}." in txt

    dec_text = "\n".join(recap["sections"]["key_decisions_and_settled_battles"]["items"])
    assert "D-YYYYMMDD-NN" not in dec_text
    assert "REJECTED" in dec_text
    assert "D-20261230-02" in dec_text
    assert "S1-03-rewind" in dec_text or "race condition" in dec_text
    assert recap["sections"]["current_frontier_and_next_move"]["active_cards"] == ["S1-03"]
    assert "S1-05" in recap["sections"]["current_frontier_and_next_move"]["ready_cards"]
    assert recap["drilldown_links"]
    assert len(recap["digest"]) == 16

    # --full expands beyond the compact cap
    full_recap = cns_recap.build_human_recap(repo, epic="EPIC_010_PUB", full=True, epic_mod=epic_mod)
    assert full_recap["line_count"] > recap["line_count"]
    assert "framework/mod_6.py" in full_recap["markdown"]

    # Tighter custom max_lines is strictly honored
    tight = cns_recap.build_human_recap(repo, epic="EPIC_010_PUB", max_lines=12, epic_mod=epic_mod)
    assert tight["line_count"] <= 12
    assert tight["text_line_count"] <= 12


def test_session_and_workstream_scopes_and_secret_scrubbing(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    _seed_epic_with_history(
        repo,
        "EPIC_020_API",
        "API Cleanup",
        cards=[
            {
                "id": "S1-01",
                "title": f"Rotate token {SYNTHETIC_API_KEY}",
                "status": "in_progress",
                "agent": "codex-worker",
                "session_id": "sess-codex-42",
                "owns_paths": ["framework/api.py"],
            }
        ],
    )
    _write_board_files(
        repo,
        presence={
            "sessions": {
                "sess-codex-42": {
                    "session_id": "sess-codex-42",
                    "agent": "codex-worker",
                    "tool": "codex",
                    "epic": "EPIC_020_API",
                    "card": "S1-01",
                    "title": f"Cleanup with {SYNTHETIC_GH_TOKEN}",
                    "status": "active",
                    "last_seen": "2027-01-01T00:00:00Z",
                    "owns_paths": ["framework/api.py"],
                }
            }
        },
        messages=[
            {
                "id": "MSG-001",
                "from_agent": "verifier",
                "to": "@all",
                "kind": "note",
                "thread_id": "thr-audit",
                "message": f"Checked secret {SYNTHETIC_API_KEY} cleanly.",
                "ts": "2027-01-01T00:01:00Z",
            }
        ],
    )

    s_recap = cns_recap.build_human_recap(repo, session="sess-codex-42", epic_mod=epic_mod)
    assert s_recap["found"] is True
    assert s_recap["scope_type"] == "session"
    assert s_recap["line_count"] <= 20
    assert SYNTHETIC_API_KEY not in s_recap["markdown"]
    assert SYNTHETIC_GH_TOKEN not in s_recap["markdown"]
    assert "[REDACTED]" in s_recap["markdown"]

    w_recap = cns_recap.build_human_recap(repo, workstream="thread:thr-audit", epic_mod=epic_mod)
    assert w_recap["found"] is True
    assert w_recap["scope_type"] == "workstream"
    assert SYNTHETIC_API_KEY not in w_recap["markdown"]


def test_priv06_non_oracle_isolation_for_recap_and_workstreams(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    _seed_epic_with_history(
        repo,
        "EPIC_001_PUB",
        "Public Feature",
        cards=[{"id": "S1-01", "title": "Public card", "status": "in_progress", "owns_paths": ["framework/pub.py"]}],
        decisions_md="## D-01 — Public choice\n- **Status:** approved\n",
    )
    _seed_epic_with_history(
        repo,
        "EPIC_099_SEC",
        "Ultra Secret Acquisition Roadmap",
        rel_parent=".cns-local/private",
        visibility="local_private",
        cards=[
            {
                "id": "S1-01",
                "title": "Top secret term sheet",
                "status": "in_progress",
                "owns_paths": [".cns-local/private/term_sheet.md"],
            }
        ],
        decisions_md="## D-99 — Secret valuation approved\n- **Status:** approved\n",
    )
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "decision_ledger.json").write_text(
        json.dumps(
            {
                "decisions": {
                    "DEC-PRIV-1": {
                        "id": "DEC-PRIV-1",
                        "epic": "EPIC_001_PUB",
                        "status": "approved",
                        "title": "Private ledger secret decision",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    _write_board_files(
        repo,
        presence={
            "sessions": {
                "sess-pub": {
                    "session_id": "sess-pub",
                    "agent": "pub-agent",
                    "epic": "EPIC_001_PUB",
                    "title": "Public session",
                    "status": "active",
                    "last_seen": "2027-01-01T00:05:00Z",
                },
                "sess-priv": {
                    "session_id": "sess-priv",
                    "agent": "priv-agent",
                    "epic": "EPIC_099_SEC",
                    "title": "Secret merger session",
                    "status": "active",
                    "private": True,
                    "scope_id": "local_private",
                    "last_seen": "2027-01-01T00:06:00Z",
                },
            }
        },
        messages=[
            {
                "id": "M-PRIV",
                "from_agent": "priv-agent",
                "epic": "EPIC_099_SEC",
                "message": "Discussing Ultra Secret Acquisition Roadmap",
                "ts": "2027-01-01T00:07:00Z",
            }
        ],
    )

    pub_viewer = cns_storage.ViewerContext.create("public_user", visible={"public"})
    owner_viewer = cns_storage.ViewerContext.local_cli("owner")

    # 1. Filtered repo recap hides all private epics, titles, decisions, sessions, paths
    pub_recap = cns_recap.build_human_recap(repo, viewer=pub_viewer, epic_mod=epic_mod)
    assert "EPIC_099_SEC" not in pub_recap["markdown"]
    assert "Acquisition" not in pub_recap["markdown"]
    assert "Private ledger secret" not in pub_recap["markdown"]
    assert "term_sheet" not in pub_recap["markdown"]
    assert pub_recap["privacy_filtered"] is True

    # 2. Non-oracle: probing private epic vs nonexistent epic yields identical opaque structure
    probe_priv = cns_recap.build_human_recap(repo, epic="EPIC_099_SEC", exclude_private=True, epic_mod=epic_mod)
    probe_none = cns_recap.build_human_recap(repo, epic="EPIC_888_NONE", exclude_private=True, epic_mod=epic_mod)
    assert probe_priv["found"] is False and probe_none["found"] is False
    assert probe_priv["not_found"] is True and probe_none["not_found"] is True
    assert probe_priv["sections"] == probe_none["sections"]
    assert probe_priv["drilldown_links"] == probe_none["drilldown_links"]
    assert probe_priv["privacy_filtered"] == probe_none["privacy_filtered"]
    assert "Acquisition" not in json.dumps(probe_priv)

    # 3. Non-oracle for ViewerContext without local_private on private session
    probe_sess_priv = cns_recap.build_human_recap(repo, session="sess-priv", viewer=pub_viewer, epic_mod=epic_mod)
    probe_sess_none = cns_recap.build_human_recap(repo, session="sess-none", viewer=pub_viewer, epic_mod=epic_mod)
    assert probe_sess_priv["found"] is False and probe_sess_none["found"] is False
    assert probe_sess_priv["sections"] == probe_sess_none["sections"]

    # 4. Cleared local_cli owner sees the private epic & ledger
    owner_recap = cns_recap.build_human_recap(repo, epic="EPIC_099_SEC", viewer=owner_viewer, epic_mod=epic_mod)
    assert owner_recap["found"] is True
    assert "Acquisition" in owner_recap["title"]

    # 5. Workstreams isolate private sessions/epics/threads cleanly
    pub_ws = cns_recap.collect_active_workstreams(repo, viewer=pub_viewer, epic_mod=epic_mod)
    pub_ws_json = json.dumps(pub_ws)
    assert "EPIC_099_SEC" not in pub_ws_json
    assert "sess-priv" not in pub_ws_json
    assert "Acquisition" not in pub_ws_json
    assert "EPIC_001_PUB" in pub_ws_json
    assert "sess-pub" in pub_ws_json

    # 6. repo_private viewer (without local_private) still cannot see local_private targets
    team_viewer = cns_storage.ViewerContext.create("team_user", visible={"public", "repo_private"})
    team_probe = cns_recap.build_human_recap(repo, epic="EPIC_099_SEC", viewer=team_viewer, epic_mod=epic_mod)
    assert team_probe["found"] is False
    assert "Acquisition" not in json.dumps(team_probe)


def test_collect_active_workstreams_aggregates_and_limits_5_to_10(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    for i in range(1, 5):
        _seed_epic_with_history(
            repo,
            f"EPIC_00{i}_WK{i}",
            f"Workstream Epic {i}",
            cards=[{"id": "S1-01", "title": f"Active work {i}", "status": "in_progress"}],
        )
    _write_board_files(
        repo,
        presence={
            "sessions": {
                f"sess-p{i}": {
                    "session_id": f"sess-p{i}",
                    "agent": f"agent-p{i}",
                    "tool": "antigravity",
                    "epic": f"EPIC_00{i}_WK{i}",
                    "status": "active",
                    "last_seen": f"2027-01-01T00:0{i}:00Z",
                }
                for i in range(1, 5)
            }
        },
        ambient={
            "sessions": {
                "sess-amb-1": {
                    "session_id": "sess-amb-1",
                    "agent": "claude-peer",
                    "tool": "claude",
                    "title": "Ambient peer edits",
                    "paths": ["framework/cns_recap.py"],
                    "last_seen": "2027-01-01T00:09:00Z",
                }
            }
        },
        messages=[
            {
                "id": "M-1",
                "from_agent": "ops-bot",
                "thread_id": "thr-release",
                "message": "Release check passed",
                "ts": "2027-01-01T00:08:00Z",
            },
            {
                "id": "M-2",
                "from_agent": "doc-bot",
                "thread_id": "thr-docs",
                "message": "Docs updated cleanly",
                "ts": "2027-01-01T00:07:00Z",
            },
        ],
    )

    ws = cns_recap.collect_active_workstreams(repo, limit=10, epic_mod=epic_mod)
    assert ws["ok"] is True
    assert 5 <= ws["count"] <= 10
    assert ws["total_available"] >= ws["count"]
    kinds = {item["kind"] for item in ws["workstreams"]}
    assert {"session", "epic"} <= kinds
    ids = [item["id"] for item in ws["workstreams"]]
    assert len(ids) == len(set(ids))
    # Active sessions/epics sort ahead of recent board threads
    assert ws["workstreams"][0]["is_active"] is True


def test_cli_register_and_cmd_recap(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _make_repo(tmp_path)
    _seed_epic_with_history(
        repo,
        "EPIC_050_CLI",
        "CLI Recap Check",
        cards=[{"id": "S1-01", "title": "Build CLI", "status": "todo"}],
    )
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="cmd")
    cns_recap.register_recap_subparser(subs)

    args = parser.parse_args(["recap", "--repo", str(repo), "--epic", "EPIC_050_CLI", "--json"])
    rc = cns_recap.cmd_recap(args, epic_mod=epic_mod)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["found"] is True
    assert payload["line_count"] <= 20

    args_txt = parser.parse_args(["recap", "--repo", str(repo), "--lines", "18"])
    rc2 = cns_recap.cmd_recap(args_txt, epic_mod=epic_mod)
    assert rc2 == 0
    out_txt = capsys.readouterr().out
    assert sum(1 for ln in out_txt.splitlines() if ln.strip()) <= 18


def test_p1_gate_parity_repo_private_viewer_and_symlink_segment_guard(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "recap_gate_repo")
    _seed_epic_with_history(
        repo,
        "EPIC_001_PUB",
        "Public Epic",
        cards=[{"id": "S1-01", "title": "Public card", "status": "in_progress"}],
    )
    _seed_epic_with_history(
        repo,
        "EPIC_002_TEM",
        "Team Repo Private Epic",
        visibility="repo_private",
        cards=[{"id": "S1-01", "title": "Team card", "status": "in_progress"}],
    )
    _seed_epic_with_history(
        repo,
        "EPIC_003_PRV",
        "Local Private Epic",
        visibility="local_private",
        rel_parent=".cns-local/private",
        cards=[{"id": "S1-01", "title": "Owner card", "status": "in_progress"}],
    )

    team_viewer = cns_storage.ViewerContext.create("team", visible={"public", "repo_private"})
    team_recap = cns_recap.build_human_recap(repo, epic="EPIC_002_TEM", viewer=team_viewer, epic_mod=epic_mod)
    assert team_recap["found"] is True
    assert team_recap["gate_decision"] == "allow_recap"
    assert team_recap["privacy_filtered"] is False

    # team_viewer still MUST NOT see local_private
    team_priv = cns_recap.build_human_recap(repo, epic="EPIC_003_PRV", viewer=team_viewer, epic_mod=epic_mod)
    assert team_priv["found"] is False
    assert "Owner card" not in json.dumps(team_priv)

    # Intermediate symlinked directory must be blocked BEFORE .resolve()
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "secret.md").write_text("outside secret", encoding="utf-8")
    link_dir = repo / "specs" / "linked_parent"
    link_dir.symlink_to(outside)
    assert cns_recap._spi_read_text(repo, link_dir / "secret.md") is None


def test_p1_hidden_epic_word_boundary_scrubbing_and_thread_scoping(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "recap_scrub_repo")
    # Non-EPIC_\d+ directory inside internal/private/
    priv_meta = repo / "internal" / "private" / "secret-deal-alpha" / "_cns"
    (priv_meta / "work").mkdir(parents=True)
    (priv_meta / "EPIC.md").write_text(
        "---\nid: secret-deal-alpha\ntitle: Secret Deal Alpha\nvisibility: local_private\nstatus: active\n---\n",
        encoding="utf-8",
    )
    (priv_meta / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: NDA negotiations\nstatus: in_progress\n---\n",
        encoding="utf-8",
    )
    _seed_epic_with_history(
        repo,
        "EPIC_010_PUB",
        "Public Scope Epic",
        cards=[
            {
                "id": "S1-01",
                "title": "Public task",
                "status": "in_progress",
                "evidence": [f"ok-receipt {SYNTHETIC_API_KEY}"],
                "owns_paths": [f"framework/ok.py"],
            }
        ],
    )
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    (local_dir / "decision_ledger.json").write_text(
        json.dumps(
            {
                "decisions": {
                    "DEC-OTHER": {
                        "id": "DEC-OTHER",
                        "epic": "EPIC_999_OTHER",
                        "status": "approved",
                        "title": "Unrelated ledger decision",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    _write_board_files(
        repo,
        presence={
            "sessions": {
                "sess-pub": {
                    "session_id": "sess-pub",
                    "agent": "pub-worker",
                    "epic": "EPIC_010_PUB",
                    "session_title": "Touches secret-deal-alpha deal",
                    "status": "active",
                    "last_seen": "2027-01-01T00:00:00Z",
                },
                "sess-clean": {
                    "session_id": "sess-clean",
                    "agent": "clean-worker",
                    "epic": "EPIC_010_PUB",
                    "title": "Clean session title",
                    "status": "active",
                    "last_seen": "2027-01-01T00:01:00Z",
                },
            }
        },
        messages=[
            {
                "id": "MSG-A",
                "from_agent": "alice",
                "thread_id": "thr-target",
                "message": "Target thread message alpha",
                "ts": "2027-01-01T00:02:00Z",
            },
            {
                "id": "MSG-B",
                "from_agent": "bob",
                "thread_id": "thr-other",
                "message": "Unrelated latest board message beta",
                "ts": "2027-01-01T00:05:00Z",
            },
        ],
    )

    pub_viewer = cns_storage.ViewerContext.create("guest", visible={"public"})
    # Presence record mentioning non-EPIC_\d+ hidden ID in session_title MUST be suppressed
    pub_recap = cns_recap.build_human_recap(repo, viewer=pub_viewer, full=True, epic_mod=epic_mod)
    assert "secret-deal-alpha" not in json.dumps(pub_recap)
    assert SYNTHETIC_API_KEY not in json.dumps(pub_recap)

    # workstream="thread:thr-target" MUST use thr-target message, NOT latest unrelated MSG-B!
    ws_recap = cns_recap.build_human_recap(repo, workstream="thread:thr-target", epic_mod=epic_mod)
    assert ws_recap["found"] is True
    assert "Target thread message alpha" in ws_recap["sections"]["goal"]["summary"]
    assert "Unrelated latest board message beta" not in json.dumps(ws_recap)
    assert "Unrelated ledger decision" not in json.dumps(ws_recap)

    # Priority: req_session > req_ws > req_epic
    prio = cns_recap.build_human_recap(
        repo,
        session="sess-clean",
        workstream="thread:thr-target",
        epic="EPIC_010_PUB",
        epic_mod=epic_mod,
    )
    assert prio["scope_type"] == "session"
    assert prio["scope_id"] == "sess-clean"


def test_p2_cli_lines_and_missing_repo_validation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _make_repo(tmp_path, "recap_cli_val")
    _seed_epic_with_history(repo, "EPIC_001_VAL", "CLI Validation", cards=[{"id": "S1-01", "title": "t"}])
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="cmd")
    cns_recap.register_recap_subparser(subs)

    assert cns_recap.cmd_recap(parser.parse_args(["recap", "--repo", str(repo), "--lines", "0"])) == 1
    assert "lines" in capsys.readouterr().err.lower()

    assert cns_recap.cmd_recap(parser.parse_args(["recap", "--repo", str(tmp_path / "does_not_exist")])) == 1
    assert "does not exist" in capsys.readouterr().err.lower()

    rc_big = cns_recap.cmd_recap(parser.parse_args(["recap", "--repo", str(repo), "--lines", "999", "--json"]))
    assert rc_big == 0
    assert json.loads(capsys.readouterr().out)["max_lines"] == 200


def test_p1_no_local_private_leak_for_repo_private_or_mount_viewers(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "recap_lp_clamp")
    _seed_epic_with_history(
        repo,
        "EPIC_001_PUB",
        "Public Work",
        cards=[
            {
                "id": "S1-01",
                "title": "Public card with leaked private path",
                "status": "in_progress",
                "owns_paths": ["framework/cns_recap.py", "internal/private/secret_plan.md", ".cns-local/private/vault.md"],
            }
        ],
    )
    _seed_epic_with_history(
        repo,
        "EPIC_002_TEM",
        "Team Work",
        visibility="repo_private",
        cards=[{"id": "S1-01", "title": "Team card", "status": "in_progress"}],
    )
    # Seed mount:team_a and mount:other epics
    _seed_epic_with_history(
        repo,
        "EPIC_003_MNT",
        "TeamA Mount Epic",
        visibility="mount:team_a",
        cards=[{"id": "S1-01", "title": "TeamA card", "status": "in_progress"}],
    )
    _seed_epic_with_history(
        repo,
        "EPIC_004_OTH",
        "Other Mount Epic",
        visibility="mount:other",
        cards=[{"id": "S1-01", "title": "OtherMountSecretCard", "status": "in_progress"}],
    )

    # Seed unlabelled presence, ambient, and board entries referencing private paths
    bdir = repo / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "presence.json").write_text(
        json.dumps(
            {
                "sessions": {
                    "sess-lp-leak": {
                        "session_id": "sess-lp-leak",
                        "agent": "lp-bot",
                        "title": "UnlabelledVaultPresence",
                        "status": "active",
                        "is_active": True,
                        "owns_paths": [".cns-local/private/secret_doc.md"],
                    },
                    "sess-ok": {
                        "session_id": "sess-ok",
                        "agent": "pub-bot",
                        "title": "PublicPresenceOk",
                        "status": "active",
                        "is_active": True,
                        "owns_paths": ["framework/cns_recap.py"],
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    (bdir / "ambient.json").write_text(
        json.dumps(
            {
                "sessions": {
                    "amb-lp-leak": {
                        "session_id": "amb-lp-leak",
                        "agent": "amb-bot",
                        "title": "UnlabelledVaultAmbient",
                        "paths": ["internal/private/deals.md"],
                    }
                },
                "leases": {},
            }
        ),
        encoding="utf-8",
    )
    cns_board.post_message(
        repo,
        from_agent="worker",
        to="all",
        kind="note",
        message="Check .cns-local/private/secret_board_note.md immediately",
    )

    for vis in ({"public", "repo_private"}, {"public", "mount:team_a"}):
        viewer = cns_storage.ViewerContext.create("scoped", visible=vis)
        rec = cns_recap.build_human_recap(repo, epic="EPIC_001_PUB", viewer=viewer, epic_mod=epic_mod)
        rec_dump = json.dumps(rec)
        assert rec["found"] is True
        assert "internal/private/" not in rec_dump
        assert ".cns-local/private/" not in rec_dump
        assert "UnlabelledVaultPresence" not in rec_dump
        assert "UnlabelledVaultAmbient" not in rec_dump
        assert "secret_board_note" not in rec_dump
        # Drilldown links include exact epic ID
        card_links = [l for l in rec["drilldown_links"] if l["kind"] == "card"]
        assert card_links and card_links[0].get("epic") == "EPIC_001_PUB"
        state_links = [l for l in rec["drilldown_links"] if l["kind"] == "state"]
        assert state_links and state_links[0].get("epic") == "EPIC_001_PUB"

        ws = cns_recap.collect_active_workstreams(repo, viewer=viewer, epic_mod=epic_mod)
        ws_dump = json.dumps(ws)
        assert "UnlabelledVaultPresence" not in ws_dump
        assert "UnlabelledVaultAmbient" not in ws_dump
        assert "secret_board_note" not in ws_dump
        assert "internal/private/" not in ws_dump
        assert ".cns-local/private/" not in ws_dump
        assert "PublicPresenceOk" in ws_dump
        assert "OtherMountSecretCard" not in ws_dump

        # Cross-mount request MUST fail closed with opaque not-found
        denied = cns_recap.build_human_recap(repo, epic="EPIC_004_OTH", viewer=viewer, epic_mod=epic_mod)
        assert denied["found"] is False
        assert "OtherMountSecretCard" not in json.dumps(denied)

    # Cleared owner viewer sees local_private paths
    owner_viewer = cns_storage.ViewerContext.create(
        "owner", visible={"public", "repo_private", "local_private"}
    )
    owner_ws = cns_recap.collect_active_workstreams(repo, viewer=owner_viewer, epic_mod=epic_mod)
    assert "UnlabelledVaultPresence" in json.dumps(owner_ws)
