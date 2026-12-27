# Microsoft Agent Framework (v1.0) Adapter for SwarmCNS

Connects a **Microsoft Agent Framework (`v1.0`) Magentic-One / graph orchestrator** to SwarmCNS via least-privilege `stdio` MCP (`core` and `readonly`) plus loopback-first A2A (`cns a2a serve` at `http://127.0.0.1:8768`).

## Highlights

- **Distinct `Writer != Auditor` handles:** Separates `maf-builder` (`core`) from `maf-auditor` (`readonly` + A2A `blind_audit_card`).
- **Human checkpoint alignment:** Maps MCP `needs_human` and A2A `input-required` (with `approval_request_id` and `decision_id`) to non-bypassable checkpoint objects (`bypass_allowed: false`).
- **Policy & scope safety:** Defaults to `exclude_private=True`, wraps external text in `<untrusted_intake>` fences, and lists all forbidden human-only escape tools.
- **Zero core dependencies:** Helper functions and `--dry-run` / `--self-test` run with Python stdlib only.

## Offline Verification

```sh
python3 examples/integrations/agent-frameworks/microsoft_agent_framework/swarmcns_maf_orchestrator.py --self-test
```

```sh
python3 examples/integrations/agent-frameworks/microsoft_agent_framework/swarmcns_maf_orchestrator.py --repo /path/to/your-repo --dry-run
```

## Optional Runtime Setup

Install Microsoft Agent Framework only in your external worker environment:

```sh
pip install agent-framework
```

Start the loopback A2A bridge and supply the bearer token through an environment variable:

```sh
~/.cns/bin/cns a2a serve --repo /path/to/your-repo --profile readonly --host 127.0.0.1 --port 8768
```

```sh
export CNS_A2A_TOKEN="<token-from-cns-a2a-token-issue>"
```
