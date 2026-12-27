"""Thin MCP + A2A starter recipe for Swarms (swarms.ai) workflows connected to SwarmCNS.

Demonstrates:
- Least-privilege MCP (`core` builder vs `readonly` auditor) and loopback A2A (`cns a2a serve`).
- Distinct ``Writer != Auditor`` handles.
- ``structuredContent`` extraction and ``needs_human`` / ``input-required`` halt handling.
- Zero top-level third-party SDK imports and an offline ``--dry-run`` / ``--self-test`` CLI mode.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Mapping

DEFAULT_CNS_BIN = "~/.cns/bin/cns"
DEFAULT_A2A_URL = "http://127.0.0.1:8768"
A2A_TOKEN_ENV = "CNS_A2A_TOKEN"

ALLOWED_PROFILES: frozenset[str] = frozenset({"readonly", "core"})
ALLOWED_A2A_SKILLS: frozenset[str] = frozenset(
    {
        "triage_ready_cards",
        "read_frontier",
        "claim_and_verify_card",
        "blind_audit_card",
        "recall_memory",
    }
)
FORBIDDEN_HUMAN_ESCAPE_TOOLS: frozenset[str] = frozenset(
    {
        "cns_trust_approve",
        "cns_allow_unsandboxed",
        "cns_override_quota",
        "cns_team_kick",
        "cns_sandbox_shell",
        "cns_sandbox_run",
        "cns_override_skeptic",
        "cns_skip_skeptic",
    }
)
UNTRUSTED_FENCE_TAGS: tuple[str, ...] = (
    "<untrusted_intake>",
    "<untrusted_recall_hit>",
    "<untrusted_peer_meta>",
    "<untrusted_card_body>",
)


def validate_swarm_handles(builder_agent: str, auditor_agent: str) -> tuple[str, str]:
    """Enforce ``Writer != Auditor`` distinct handles across Swarms agents."""
    builder = str(builder_agent or "").strip()
    auditor = str(auditor_agent or "").strip()
    if not builder or not auditor:
        raise ValueError("Both builder_agent and auditor_agent handles must be non-empty")
    if builder.lower() == auditor.lower():
        raise ValueError(
            f"Writer != Auditor violation: builder and auditor handles must differ (got {builder!r})"
        )
    return builder, auditor


def build_swarms_mcp_config(
    repo_root: str | Path,
    *,
    profile: str,
    agent_handle: str,
    cns_bin: str = DEFAULT_CNS_BIN,
) -> dict[str, Any]:
    """Build stdio MCP server configuration for a Swarms agent node."""
    if profile not in ALLOWED_PROFILES:
        raise ValueError(f"Swarms recipe permits only 'readonly' or 'core' profiles (got {profile!r})")
    clean_agent = str(agent_handle or "").strip()
    if not clean_agent:
        raise ValueError("agent_handle must be non-empty")
    resolved_bin = str(Path(cns_bin).expanduser()) if cns_bin.startswith("~") else cns_bin
    return {
        "transport": "stdio",
        "command": resolved_bin,
        "args": [
            "--repo",
            str(Path(repo_root).expanduser().resolve()),
            "mcp",
            "serve",
            "--profile",
            profile,
            "--agent",
            clean_agent,
        ],
    }


def build_swarms_a2a_request(
    skill: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    task_id: str = "swarms-task-001",
    base_url: str = DEFAULT_A2A_URL,
    token_env: str = A2A_TOKEN_ENV,
    exclude_private: bool = True,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 ``tasks/send`` envelope for ``cns a2a serve``."""
    if skill not in ALLOWED_A2A_SKILLS:
        raise ValueError(f"Unsupported A2A skill {skill!r}; expected one of {sorted(ALLOWED_A2A_SKILLS)}")
    payload_args = dict(arguments or {})
    if skill in ("triage_ready_cards", "recall_memory") and exclude_private:
        payload_args.setdefault("exclude_private", True)
    clean_url = base_url.rstrip("/")
    return {
        "agent_card_url": f"{clean_url}/.well-known/agent.json",
        "rpc_url": f"{clean_url}/a2a",
        "headers": {
            "Content-Type": "application/json",
            "Authorization": f"Bearer ${{{token_env}}}",
        },
        "token_env": token_env,
        "token_configured": bool(os.environ.get(token_env, "").strip()),
        "body": {
            "jsonrpc": "2.0",
            "id": task_id,
            "method": "tasks/send",
            "params": {
                "id": task_id,
                "skill": skill,
                "arguments": payload_args,
            },
        },
    }


def extract_structured_content(mcp_response: Mapping[str, Any]) -> dict[str, Any]:
    """Extract MCP ``2025-06-18`` ``structuredContent`` with safe JSON text fallback."""
    sc = mcp_response.get("structuredContent")
    if isinstance(sc, Mapping):
        return dict(sc)
    content = mcp_response.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, Mapping) and isinstance(first.get("text"), str):
            try:
                parsed = json.loads(first["text"])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return {"raw_text": first["text"]}
    return {}


def inspect_workflow_gate(response: Mapping[str, Any]) -> dict[str, Any]:
    """Detect MCP ``needs_human`` or A2A ``input-required`` interrupts cleanly."""
    status = response.get("status")
    if isinstance(status, Mapping) and str(status.get("state") or "").strip().lower() == "input-required":
        return {
            "halt": True,
            "reason_code": "input-required",
            "approval_request_id": str(status.get("approval_request_id") or ""),
            "decision_id": str(status.get("decision_id") or ""),
            "message": str(status.get("message") or ""),
        }
    payload = (
        extract_structured_content(response)
        if ("structuredContent" in response or "content" in response)
        else dict(response)
    )
    outcome = str(payload.get("outcome_state") or "unknown").strip().lower()
    halt = outcome in ("needs_human", "refused") or bool(payload.get("needs_human")) or bool(payload.get("awaiting"))
    return {
        "halt": halt,
        "reason_code": outcome,
        "approval_request_id": str(payload.get("approval_request_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "message": str(payload.get("message") or payload.get("question") or payload.get("reason") or ""),
    }


def fence_untrusted_text(text: str) -> str:
    """Wrap external text in ``<untrusted_intake>`` tags so agents treat it strictly as data."""
    raw = str(text or "")
    if any(tag in raw for tag in UNTRUSTED_FENCE_TAGS):
        return raw
    return f"<untrusted_intake>\n{raw}\n</untrusted_intake>"


def build_swarms_workflow_spec(
    repo_root: str | Path,
    *,
    card_id: str = "S1-01",
    builder_agent: str = "swarms-builder",
    auditor_agent: str = "swarms-auditor",
    a2a_base_url: str = DEFAULT_A2A_URL,
    cns_bin: str = DEFAULT_CNS_BIN,
) -> dict[str, Any]:
    """Return a thin Swarms SequentialWorkflow specification bound to SwarmCNS."""
    b_handle, a_handle = validate_swarm_handles(builder_agent, auditor_agent)
    return {
        "framework": "swarms",
        "workflow": "SequentialWorkflow",
        "card_id": card_id,
        "agents": [
            {
                "name": "SwarmCNSBuilder",
                "agent_handle": b_handle,
                "profile": "core",
                "mcp": build_swarms_mcp_config(repo_root, profile="core", agent_handle=b_handle, cns_bin=cns_bin),
            },
            {
                "name": "SwarmCNSAuditor",
                "agent_handle": a_handle,
                "profile": "readonly",
                "mcp": build_swarms_mcp_config(repo_root, profile="readonly", agent_handle=a_handle, cns_bin=cns_bin),
                "a2a": build_swarms_a2a_request(
                    "blind_audit_card",
                    {"apply": False, "card_id": card_id},
                    task_id=f"swarms-audit-{card_id}",
                    base_url=a2a_base_url,
                ),
            },
        ],
        "policy": {
            "respect_action_policy": "cns/action_policy.yaml",
            "exclude_private_default": True,
            "forbidden_tools": sorted(FORBIDDEN_HUMAN_ESCAPE_TOOLS),
            "halt_on": ["needs_human", "input-required", "refused"],
        },
    }


def run_self_test(repo_root: str | Path = ".") -> dict[str, Any]:
    """Run offline pure-stdlib self-test for the Swarms starter recipe."""
    spec = build_swarms_workflow_spec(repo_root)
    assert spec["agents"][0]["agent_handle"] != spec["agents"][1]["agent_handle"]

    mcp_gate = inspect_workflow_gate({"structuredContent": {"outcome_state": "needs_human", "decision_id": "DEC-004"}})
    assert mcp_gate["halt"] is True and mcp_gate["decision_id"] == "DEC-004"

    a2a_gate = inspect_workflow_gate(
        {"status": {"state": "input-required", "approval_request_id": "apr_112233445566"}}
    )
    assert a2a_gate["halt"] is True and a2a_gate["reason_code"] == "input-required"

    assert fence_untrusted_text("external note").startswith("<untrusted_intake>")
    return {"ok": True, "adapter": "swarms", "spec": spec, "mcp_gate": mcp_gate, "a2a_gate": a2a_gate}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SwarmCNS Swarms (swarms.ai) starter recipe")
    parser.add_argument("--repo", default=".", help="Path to a SwarmCNS-managed repository")
    parser.add_argument("--card", default="S1-01")
    parser.add_argument("--builder-agent", default="swarms-builder")
    parser.add_argument("--auditor-agent", default="swarms-auditor")
    parser.add_argument("--a2a-url", default=DEFAULT_A2A_URL)
    parser.add_argument("--dry-run", action="store_true", help="Print workflow MCP/A2A spec")
    parser.add_argument("--self-test", action="store_true", help="Run offline contract self-test")
    args = parser.parse_args(argv)

    if args.self_test:
        print(json.dumps(run_self_test(args.repo), indent=2))
        return 0

    spec = build_swarms_workflow_spec(
        args.repo,
        card_id=args.card,
        builder_agent=args.builder_agent,
        auditor_agent=args.auditor_agent,
        a2a_base_url=args.a2a_url,
    )
    if args.dry_run:
        print(json.dumps({"ok": True, "mode": "dry_run", "spec": spec}, indent=2))
        return 0

    print(json.dumps({"ok": True, "mode": "spec_only", "spec": spec}, indent=2))
    return 0


__all__ = [
    "A2A_TOKEN_ENV",
    "ALLOWED_A2A_SKILLS",
    "ALLOWED_PROFILES",
    "DEFAULT_A2A_URL",
    "DEFAULT_CNS_BIN",
    "FORBIDDEN_HUMAN_ESCAPE_TOOLS",
    "build_swarms_a2a_request",
    "build_swarms_mcp_config",
    "build_swarms_workflow_spec",
    "extract_structured_content",
    "fence_untrusted_text",
    "inspect_workflow_gate",
    "main",
    "run_self_test",
    "validate_swarm_handles",
]


if __name__ == "__main__":
    raise SystemExit(main())
