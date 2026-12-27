/**
 * Idiomatic Mastra TypeScript workflow adapter for SwarmCNS (MCP 2025-06-18 + A2A).
 *
 * Bridges SwarmCNS stdio MCP (`core` / `readonly`) and loopback A2A (`cns a2a serve`)
 * using pure erasable TypeScript syntax with zero core dependencies in SwarmCNS.
 *
 * Invariants:
 * - Distinct `Writer != Auditor` agent handles (`mastra-builder` vs `mastra-auditor`).
 * - Direct `structuredContent` parsing with safe JSON text fallback.
 * - Clean `suspend()` / `resume` mapping for MCP `needs_human` and A2A `input-required`
 *   without bypassing `cns/action_policy.yaml`.
 * - `PRIV-06` `exclude_private: true` default and `<untrusted_*>` intake fencing.
 */

export type SwarmCnsProfile = "readonly" | "core";

export interface McpContentItem {
  type?: string;
  text?: string;
}

export interface McpToolResponse {
  isError?: boolean;
  structuredContent?: Record<string, unknown>;
  content?: McpContentItem[];
  status?: {
    state?: string;
    message?: string;
    approval_request_id?: string;
    decision_id?: string;
  };
}

export interface MastraMcpServerConfig {
  command: string;
  args: string[];
}

export interface HumanSuspendPayload {
  suspended: boolean;
  reason: string;
  outcomeState: string;
  decisionId: string;
  approvalRequestId: string;
  bypassAllowed: false;
}

export interface MastraWorkflowSpec {
  framework: "mastra";
  cardId: string;
  builderHandle: string;
  auditorHandle: string;
  servers: {
    swarmcns_core: MastraMcpServerConfig;
    swarmcns_readonly: MastraMcpServerConfig;
  };
  a2a: {
    agentCardUrl: string;
    rpcUrl: string;
    tokenEnv: string;
  };
  policy: {
    excludePrivateDefault: true;
    respectActionPolicy: "cns/action_policy.yaml";
    forbiddenTools: string[];
    suspendOn: string[];
  };
}

export const DEFAULT_CNS_BIN = "~/.cns/bin/cns";
export const DEFAULT_A2A_URL = "http://127.0.0.1:8768";
export const A2A_TOKEN_ENV = "CNS_A2A_TOKEN";

export const FORBIDDEN_HUMAN_ESCAPE_TOOLS: readonly string[] = [
  "cns_allow_unsandboxed",
  "cns_override_quota",
  "cns_override_skeptic",
  "cns_sandbox_run",
  "cns_sandbox_shell",
  "cns_skip_skeptic",
  "cns_team_kick",
  "cns_trust_approve",
];

const UNTRUSTED_FENCE_TAGS: readonly string[] = [
  "<untrusted_intake>",
  "<untrusted_recall_hit>",
  "<untrusted_peer_meta>",
  "<untrusted_card_body>",
];

export function validateWriterAuditorHandles(
  builderAgent: string,
  auditorAgent: string,
): { builderHandle: string; auditorHandle: string } {
  const builderHandle = builderAgent.trim();
  const auditorHandle = auditorAgent.trim();
  if (!builderHandle || !auditorHandle) {
    throw new Error("Both builderAgent and auditorAgent handles must be non-empty");
  }
  if (builderHandle.toLowerCase() === auditorHandle.toLowerCase()) {
    throw new Error(
      `Writer != Auditor violation: builder and auditor handles must differ (got '${builderHandle}')`,
    );
  }
  return { builderHandle, auditorHandle };
}

export function buildMastraMcpServerConfig(
  repoRoot: string,
  profile: SwarmCnsProfile,
  agentHandle: string,
  cnsBin: string = DEFAULT_CNS_BIN,
): MastraMcpServerConfig {
  if (profile !== "readonly" && profile !== "core") {
    throw new Error(`Mastra adapter permits only 'readonly' or 'core' profiles (got '${String(profile)}')`);
  }
  const cleanAgent = agentHandle.trim();
  if (!cleanAgent) {
    throw new Error("agentHandle must be non-empty");
  }
  return {
    command: cnsBin,
    args: ["--repo", repoRoot, "mcp", "serve", "--profile", profile, "--agent", cleanAgent],
  };
}

export function extractStructuredContent(mcpResponse: McpToolResponse): Record<string, unknown> {
  if (mcpResponse.structuredContent && typeof mcpResponse.structuredContent === "object") {
    return { ...mcpResponse.structuredContent };
  }
  const first = mcpResponse.content?.[0];
  if (first && typeof first.text === "string") {
    try {
      const parsed: unknown = JSON.parse(first.text);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>;
      }
    } catch {
      return { raw_text: first.text };
    }
  }
  return {};
}

export function inspectForHumanSuspend(response: McpToolResponse): HumanSuspendPayload {
  const statusState = response.status?.state?.trim().toLowerCase() ?? "";
  if (statusState === "input-required") {
    return {
      suspended: true,
      reason: response.status?.message ?? "Human input required by A2A gate.",
      outcomeState: "input-required",
      decisionId: response.status?.decision_id ?? "",
      approvalRequestId: response.status?.approval_request_id ?? "",
      bypassAllowed: false,
    };
  }
  const payload = extractStructuredContent(response);
  const outcomeState = String(payload["outcome_state"] ?? "unknown").trim().toLowerCase();
  const suspended =
    outcomeState === "needs_human" ||
    Boolean(payload["needs_human"]) ||
    Boolean(payload["awaiting"]);
  return {
    suspended,
    reason: String(payload["message"] ?? payload["question"] ?? payload["reason"] ?? ""),
    outcomeState,
    decisionId: String(payload["decision_id"] ?? ""),
    approvalRequestId: String(payload["approval_request_id"] ?? ""),
    bypassAllowed: false,
  };
}

export function fenceUntrustedText(text: string): string {
  const raw = String(text ?? "");
  if (UNTRUSTED_FENCE_TAGS.some((tag) => raw.includes(tag))) {
    return raw;
  }
  return `<untrusted_intake>\n${raw}\n</untrusted_intake>`;
}

export function buildMastraWorkflowSpec(
  repoRoot: string,
  options?: {
    cardId?: string;
    builderAgent?: string;
    auditorAgent?: string;
    a2aBaseUrl?: string;
    cnsBin?: string;
  },
): MastraWorkflowSpec {
  const cardId = options?.cardId ?? "S1-01";
  const a2aBaseUrl = (options?.a2aBaseUrl ?? DEFAULT_A2A_URL).replace(/\/+$/, "");
  const cnsBin = options?.cnsBin ?? DEFAULT_CNS_BIN;
  const { builderHandle, auditorHandle } = validateWriterAuditorHandles(
    options?.builderAgent ?? "mastra-builder",
    options?.auditorAgent ?? "mastra-auditor",
  );

  return {
    framework: "mastra",
    cardId,
    builderHandle,
    auditorHandle,
    servers: {
      swarmcns_core: buildMastraMcpServerConfig(repoRoot, "core", builderHandle, cnsBin),
      swarmcns_readonly: buildMastraMcpServerConfig(repoRoot, "readonly", auditorHandle, cnsBin),
    },
    a2a: {
      agentCardUrl: `${a2aBaseUrl}/.well-known/agent.json`,
      rpcUrl: `${a2aBaseUrl}/a2a`,
      tokenEnv: A2A_TOKEN_ENV,
    },
    policy: {
      excludePrivateDefault: true,
      respectActionPolicy: "cns/action_policy.yaml",
      forbiddenTools: [...FORBIDDEN_HUMAN_ESCAPE_TOOLS],
      suspendOn: ["needs_human", "input-required", "refused"],
    },
  };
}

/**
 * Create a runnable Mastra workflow using optional `@mastra/core` and `@mastra/mcp` packages.
 * Lazy dynamic imports keep this module dependency-free for offline contract checks.
 */
export async function createSwarmCnsMastraWorkflow(
  repoRoot: string,
  options?: {
    cardId?: string;
    builderAgent?: string;
    auditorAgent?: string;
    a2aBaseUrl?: string;
    cnsBin?: string;
  },
): Promise<{ workflow: unknown; spec: MastraWorkflowSpec }> {
  const spec = buildMastraWorkflowSpec(repoRoot, options);

  const { createStep, createWorkflow } = (await import("@mastra/core/workflows")) as {
    createStep: (def: Record<string, unknown>) => unknown;
    createWorkflow: (def: Record<string, unknown>) => {
      then: (step: unknown) => { commit: () => unknown };
    };
  };
  const { MCPClient } = (await import("@mastra/mcp")) as {
    MCPClient: new (cfg: { servers: Record<string, MastraMcpServerConfig> }) => {
      getTools: () => Promise<Record<string, { execute: (args: Record<string, unknown>) => Promise<McpToolResponse> }>>;
    };
  };

  const recallStep = createStep({
    id: "swarmcns-recall-context",
    execute: async (ctx: {
      inputData: { cardId: string; excludePrivate?: boolean };
      resumeData?: { approved?: boolean; decisionId?: string };
      suspend: (payload: HumanSuspendPayload) => Promise<unknown>;
    }) => {
      const mcp = new MCPClient({ servers: { swarmcns_readonly: spec.servers.swarmcns_readonly } });
      const tools = await mcp.getTools();
      const response = await tools["cns_recall_related"].execute({
        query: ctx.inputData.cardId,
        exclude_private: ctx.inputData.excludePrivate ?? true,
        limit: 5,
      });
      const gate = inspectForHumanSuspend(response);
      if (gate.suspended && !ctx.resumeData?.approved) {
        await ctx.suspend(gate);
      }
      return {
        cardId: ctx.inputData.cardId,
        outcomeState: gate.outcomeState,
        payload: extractStructuredContent(response),
        resumed: Boolean(ctx.resumeData?.approved),
      };
    },
  });

  const workflow = createWorkflow({
    id: "swarmcns-mastra-workflow",
  })
    .then(recallStep)
    .commit();

  return { workflow, spec };
}
