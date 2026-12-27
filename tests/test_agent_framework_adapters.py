"""Offline contract, syntax, hygiene, and link tests for EPIC_069_A2A/S2-03.

Validates the 5 new zero-core-dependency starter adapters in
``examples/integrations/agent-frameworks/`` (Agno, Mastra TS, AWS Strands,
Microsoft Agent Framework v1.0, and Swarms/Dify) plus the updated index README.

Zero third-party SDK installs required and zero network calls.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import py_compile
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS_DIR = ROOT / "examples" / "integrations" / "agent-frameworks"

NEW_PYTHON_ADAPTERS: tuple[tuple[str, str], ...] = (
    ("agno/swarmcns_agno_team.py", "swarmcns_agno_test"),
    ("aws_strands/swarmcns_strands_swarm.py", "swarmcns_strands_test"),
    ("microsoft_agent_framework/swarmcns_maf_orchestrator.py", "swarmcns_maf_test"),
    ("swarms_and_dify/swarmcns_swarms_recipe.py", "swarmcns_swarms_test"),
)

NEW_ALL_FILES: tuple[str, ...] = (
    "README.md",
    "agno/swarmcns_agno_team.py",
    "agno/README.md",
    "mastra/swarmcns_mastra_workflow.ts",
    "mastra/README.md",
    "aws_strands/swarmcns_strands_swarm.py",
    "aws_strands/README.md",
    "microsoft_agent_framework/swarmcns_maf_orchestrator.py",
    "microsoft_agent_framework/README.md",
    "swarms_and_dify/swarmcns_swarms_recipe.py",
    "swarms_and_dify/dify_mcp_tool_node.json",
    "swarms_and_dify/README.md",
)

ALLOWED_TOP_LEVEL_STDLIB: frozenset[str] = frozenset(
    {
        "__future__",
        "argparse",
        "json",
        "os",
        "pathlib",
        "typing",
    }
)

LEGACY_TOKEN_RE = re.compile(r"\b(?:EOS|eos_[a-z0-9_]+)\b")
SECRET_LITERAL_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9_-]{12,}\b|\bgh[pousr]_[A-Za-z0-9]{16,}\b|\bcns_(?:a2a|mcp)_[A-Za-z0-9_-]{8,}\b|\bcnsapr_[A-Za-z0-9_-]{8,}\b)"
)
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _load_module(rel_path: str, mod_name: str) -> Any:
    path = ADAPTERS_DIR / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_ts_delimiter_balance(source: str) -> None:
    """Verify balanced ``{}``, ``()``, and ``[]`` outside strings and comments."""
    stack: list[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    i = 0
    n = len(source)
    state = "code"
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                i += 2
                continue
            if ch == "'":
                state = "sq"
            elif ch == '"':
                state = "dq"
            elif ch == "`":
                state = "tpl"
            elif ch in "([{":
                stack.append(ch)
            elif ch in ")]}":
                assert stack and stack[-1] == pairs[ch], f"Unbalanced delimiter {ch!r} at offset {i}"
                stack.pop()
        elif state == "line_comment":
            if ch == "\n":
                state = "code"
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
                continue
        elif state == "sq":
            if ch == "\\":
                i += 2
                continue
            if ch == "'":
                state = "code"
        elif state == "dq":
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                state = "code"
        elif state == "tpl":
            if ch == "\\":
                i += 2
                continue
            if ch == "`":
                state = "code"
        i += 1
    assert state == "code", f"Unterminated lexical state {state!r} in TypeScript source"
    assert not stack, f"Unclosed delimiters remaining in TypeScript source: {stack!r}"


def test_all_new_adapter_files_hygiene_and_zero_core_deps() -> None:
    for rel in NEW_ALL_FILES:
        path = ADAPTERS_DIR / rel
        assert path.is_file(), f"Missing file: {path}"
        text = path.read_text(encoding="utf-8")
        assert not LEGACY_TOKEN_RE.search(text), f"Legacy EOS token found in {rel}"
        assert not SECRET_LITERAL_RE.search(text), f"Hardcoded secret-like literal found in {rel}"
        assert "urlopen(" not in text, f"Unexpected bare urlopen() in {rel}"
        if rel.endswith(".py"):
            tree = ast.parse(text, filename=rel)
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert alias.name.split(".")[0] in ALLOWED_TOP_LEVEL_STDLIB, (
                            f"Non-stdlib top-level import {alias.name!r} in {rel}"
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert node.module.split(".")[0] in ALLOWED_TOP_LEVEL_STDLIB, (
                        f"Non-stdlib top-level import {node.module!r} in {rel}"
                    )
            for sub in ast.walk(tree):
                if isinstance(sub, ast.Call):
                    if isinstance(sub.func, ast.Name):
                        assert sub.func.id not in {"eval", "exec"}, f"Forbidden call {sub.func.id} in {rel}"
                    for kw in sub.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                            assert kw.value.value is not True, f"shell=True forbidden in {rel}"


@pytest.mark.parametrize("rel_path,_mod_name", NEW_PYTHON_ADAPTERS)
def test_python_adapters_compile_and_run_offline_cli(rel_path: str, _mod_name: str, tmp_path: Path) -> None:
    adapter_path = ADAPTERS_DIR / rel_path
    pyc_path = tmp_path / (adapter_path.stem + ".pyc")
    py_compile.compile(str(adapter_path), cfile=str(pyc_path), doraise=True)

    self_test_proc = subprocess.run(
        [sys.executable, str(adapter_path), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert self_test_proc.returncode == 0, self_test_proc.stderr
    self_test_data = json.loads(self_test_proc.stdout)
    assert self_test_data["ok"] is True

    dry_run_proc = subprocess.run(
        [sys.executable, str(adapter_path), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_run_proc.returncode == 0, dry_run_proc.stderr
    dry_run_data = json.loads(dry_run_proc.stdout)
    assert dry_run_data["ok"] is True
    assert dry_run_data["mode"] == "dry_run"


def test_agno_adapter_contracts(tmp_path: Path) -> None:
    mod = _load_module("agno/swarmcns_agno_team.py", "swarmcns_agno_contract")
    with pytest.raises(ValueError, match="Writer != Auditor"):
        mod.validate_writer_auditor_handles("same-agent", "SAME-AGENT")
    with pytest.raises(ValueError, match="readonly"):
        mod.build_agno_mcp_config(tmp_path, profile="full", agent_handle="agno-builder")

    a2a_req = mod.build_agno_a2a_request("triage_ready_cards", {"epic": "EPIC_069_A2A"})
    assert a2a_req["agent_card_url"].endswith("/.well-known/agent.json")
    assert a2a_req["rpc_url"].endswith("/a2a")
    assert a2a_req["headers"]["Authorization"] == "Bearer ${CNS_A2A_TOKEN}"
    assert a2a_req["body"]["params"]["arguments"]["exclude_private"] is True

    mcp_gate = mod.inspect_human_interrupt(
        {"content": [{"type": "text", "text": json.dumps({"outcome_state": "needs_human", "decision_id": "DEC-99"})}]}
    )
    assert mcp_gate["paused"] is True and mcp_gate["decision_id"] == "DEC-99"

    a2a_gate = mod.inspect_human_interrupt(
        {"status": {"state": "input-required", "approval_request_id": "apr_0123456789ab"}}
    )
    assert a2a_gate["paused"] is True and a2a_gate["state"] == "input-required"


def test_aws_strands_adapter_contracts(tmp_path: Path) -> None:
    mod = _load_module("aws_strands/swarmcns_strands_swarm.py", "swarmcns_strands_contract")
    with pytest.raises(ValueError, match="Writer != Auditor"):
        mod.validate_peer_handles("peer", "peer")
    with pytest.raises(ValueError, match="linked Git worktree"):
        mod.build_strands_swarm_spec(tmp_path, require_linked_worktree=True)

    ro_pred = mod.make_strands_tool_allowed_predicate("readonly")
    core_pred = mod.make_strands_tool_allowed_predicate("core")
    assert ro_pred({"name": "cns_ready", "annotations": {"readOnlyHint": True}}) is True
    assert ro_pred({"name": "cns_claim", "annotations": {"readOnlyHint": False}}) is False
    for esc in mod.FORBIDDEN_HUMAN_ESCAPE_TOOLS:
        assert ro_pred({"name": esc, "annotations": {"readOnlyHint": True}}) is False
        assert core_pred({"name": esc, "annotations": {"readOnlyHint": True}}) is False

    assert mod.evaluate_peer_handoff({"structuredContent": {"outcome_state": "needs_human"}})["next_action"] == "interrupt_human"
    assert mod.evaluate_peer_handoff({"structuredContent": {"outcome_state": "refused"}})["next_action"] == "halt_refused"
    assert mod.evaluate_peer_handoff({"structuredContent": {"outcome_state": "done"}})["next_action"] == "handoff_to_auditor"


def test_microsoft_agent_framework_adapter_contracts(tmp_path: Path) -> None:
    mod = _load_module("microsoft_agent_framework/swarmcns_maf_orchestrator.py", "swarmcns_maf_contract")
    with pytest.raises(ValueError, match="Writer != Auditor"):
        mod.validate_orchestrator_handles("maf-x", "MAF-X")

    spec = mod.build_maf_orchestrator_spec(tmp_path, card_id="S2-03")
    assert spec["version_target"] == "1.0"
    assert spec["nodes"][0]["profile"] == "core"
    assert spec["nodes"][1]["profile"] == "readonly"
    assert spec["nodes"][1]["a2a"]["agent_card_url"].endswith("/.well-known/agent.json")
    assert spec["policy"]["bypass_allowed"] is False

    cp = mod.build_human_checkpoint_payload(
        {"status": {"state": "input-required", "approval_request_id": "apr_deadbeef0123", "decision_id": "DEC-42"}},
        card_id="S2-03",
    )
    assert cp["checkpoint_required"] is True
    assert cp["bypass_allowed"] is False
    assert cp["approval_request_id"] == "apr_deadbeef0123"
    assert cp["decision_id"] == "DEC-42"


def test_swarms_and_dify_contracts() -> None:
    mod = _load_module("swarms_and_dify/swarmcns_swarms_recipe.py", "swarmcns_swarms_contract")
    with pytest.raises(ValueError, match="Writer != Auditor"):
        mod.validate_swarm_handles("bot", "bot")
    assert mod.inspect_workflow_gate({"structuredContent": {"outcome_state": "needs_human"}})["halt"] is True
    assert mod.inspect_workflow_gate({"status": {"state": "input-required"}})["halt"] is True

    dify_path = ADAPTERS_DIR / "swarms_and_dify" / "dify_mcp_tool_node.json"
    dify = json.loads(dify_path.read_text(encoding="utf-8"))
    assert dify["agent_handles"]["builder"] != dify["agent_handles"]["auditor"]
    assert dify["agent_handles"]["require_distinct"] is True
    assert dify["a2a_bridge"]["agent_card_url"].endswith("/.well-known/agent.json")
    assert "${CNS_A2A_TOKEN}" in dify["a2a_bridge"]["auth_header"]
    assert dify["human_interrupt_routing"]["bypass_allowed"] is False
    assert "input-required" in dify["human_interrupt_routing"]["a2a_pause_values"]
    assert "needs_human" in dify["human_interrupt_routing"]["mcp_pause_values"]
    assert "cns_trust_approve" in dify["forbidden_human_escape_tools"]


def test_mastra_typescript_adapter_balance_and_contract() -> None:
    ts_path = ADAPTERS_DIR / "mastra" / "swarmcns_mastra_workflow.ts"
    src = ts_path.read_text(encoding="utf-8")
    _check_ts_delimiter_balance(src)
    for token in (
        "validateWriterAuditorHandles",
        "buildMastraMcpServerConfig",
        "extractStructuredContent",
        "inspectForHumanSuspend",
        "buildMastraWorkflowSpec",
        "createSwarmCnsMastraWorkflow",
        "structuredContent",
        "needs_human",
        "input-required",
        "/.well-known/agent.json",
        "cns/action_policy.yaml",
        "exclude_private",
        "CNS_A2A_TOKEN",
        "suspend(",
    ):
        assert token in src, f"Missing expected contract token {token!r} in Mastra adapter"

    # When Node 24+ is available locally, execute the pure erasable-TS helpers directly.
    node_bin = shutil.which("node")
    if node_bin is not None:
        script = (
            f"import({json.dumps(ts_path.as_uri())}).then((m) => {{"
            "const spec = m.buildMastraWorkflowSpec('/tmp/repo');"
            "if (spec.builderHandle === spec.auditorHandle) throw new Error('dup handles');"
            "const g1 = m.inspectForHumanSuspend({structuredContent:{outcome_state:'needs_human',decision_id:'DEC-7'}});"
            "if (!g1.suspended || g1.bypassAllowed !== false) throw new Error('mcp gate failed');"
            "const g2 = m.inspectForHumanSuspend({status:{state:'input-required',approval_request_id:'apr_0123456789ab'}});"
            "if (!g2.suspended || g2.outcomeState !== 'input-required') throw new Error('a2a gate failed');"
            "const fenced = m.fenceUntrustedText('hello');"
            "if (!fenced.startsWith('<untrusted_intake>')) throw new Error('fence failed');"
            "console.log(JSON.stringify({ok:true,builder:spec.builderHandle,auditor:spec.auditorHandle}));"
            "});"
        )
        proc = subprocess.run([node_bin, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
        if "ERR_UNKNOWN_FILE_EXTENSION" not in proc.stderr and "SyntaxError" not in proc.stderr:
            assert proc.returncode == 0, proc.stderr
            assert json.loads(proc.stdout)["ok"] is True
        else:
            # Older Node versions without native TypeScript type stripping.
            assert int(subprocess.check_output([node_bin, "-p", "process.versions.node.split('.')[0]"], text=True).strip()) < 22, proc.stderr


def test_readme_links_and_all_nine_integrations_indexed() -> None:
    readme_files = (
        ADAPTERS_DIR / "README.md",
        ADAPTERS_DIR / "agno" / "README.md",
        ADAPTERS_DIR / "mastra" / "README.md",
        ADAPTERS_DIR / "aws_strands" / "README.md",
        ADAPTERS_DIR / "microsoft_agent_framework" / "README.md",
        ADAPTERS_DIR / "swarms_and_dify" / "README.md",
    )
    for md_path in readme_files:
        text = md_path.read_text(encoding="utf-8")
        for target in MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (md_path.parent / target.split("#", 1)[0]).resolve()
            assert resolved.is_file(), f"Broken relative link {target!r} in {md_path}"

    index_text = (ADAPTERS_DIR / "README.md").read_text(encoding="utf-8")
    for name in (
        "LangGraph",
        "CrewAI",
        "Google ADK",
        "OpenAI Agents SDK",
        "Agno",
        "Mastra",
        "AWS Strands",
        "Microsoft Agent Framework",
        "Swarms & Dify",
    ):
        assert name in index_text, f"Missing framework {name!r} in index README"
