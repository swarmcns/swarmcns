# Mastra TypeScript Adapter for SwarmCNS

Connects a **Mastra TypeScript workflow** to SwarmCNS over `stdio` MCP (`core` and `readonly`) and documents loopback A2A (`http://127.0.0.1:8768`) endpoints with clean `suspend()` / `resume` handling.

## Highlights

- **Direct `structuredContent` parsing:** Reads MCP `2025-06-18` `structuredContent` with safe JSON text fallback.
- **Suspend / resume interrupts:** Maps MCP `needs_human` and A2A `input-required` (preserving `decisionId` and `approvalRequestId`) into `HumanSuspendPayload` (`bypassAllowed: false`) without bypassing `cns/action_policy.yaml`.
- **Distinct `Writer != Auditor` handles:** Separates `mastra-builder` (`core`) from `mastra-auditor` (`readonly`).
- **Zero core dependencies:** Uses lazy dynamic imports for `@mastra/core` and `@mastra/mcp` and pure erasable TypeScript syntax.

## Optional Runtime Setup

Install Mastra packages only in your external TypeScript worker project:

```sh
npm install @mastra/core @mastra/mcp
```

Start the loopback A2A bridge and export a bearer token via environment variable (never hardcode secrets):

```sh
~/.cns/bin/cns a2a serve --repo /path/to/your-repo --profile readonly --host 127.0.0.1 --port 8768
```

```sh
export CNS_A2A_TOKEN="<token-from-cns-a2a-token-issue>"
```
