// Stdio MCP server that forwards CC permission prompts to the control plane's approval API through the node
// tunnel. Behaviour mirrors the Python bridge (modules/mcp/infrastructure/approve_bridge.py): same tool name,
// parameters, single long-poll for the verdict, and any channel failure turns into an automatic deny.
export const MCP_PROTOCOL_VERSION = "2025-06-18";
export const SERVER_NAME = "open-go-work-pilot";
export const SERVER_VERSION = "1.0";
export const TOOL_NAME = "approve";
export const TOOL_DESCRIPTION = "宿主审批:Web 审批卡裁决 CC 的权限/计划/提问";
// Server-side window is 110s; keep 5s of slack so the server answers before the client gives up.
export const POLL_WAIT_SECONDS = 105;
export const POST_TIMEOUT_MS = 10_000;
const POLL_EXTRA_TIMEOUT_MS = 10_000;
const MS_PER_SECOND = 1000;
export const APPROVALS_PATH = "/approvals/api/internal/approvals";
export const SESSION_ENV = "OGW_CC_SID";

export interface Verdict {
  behavior?: string;
  message?: string;
}

/** Network seam; the real one is fetch against the node tunnel, tests inject a fake. */
export interface BridgeHttp {
  post(body: Record<string, unknown>): Promise<{ id: number }>;
  poll(approvalId: number, waitSeconds: number): Promise<Verdict>;
}

export interface BridgeDeps {
  http: BridgeHttp;
  send: (message: Record<string, unknown>) => void;
  sessionId: string;
}

interface JsonRpcMessage {
  id?: unknown;
  method?: string;
  params?: { arguments?: { tool_name?: string; input?: Record<string, unknown> } };
}

function denyText(message: string): string {
  return JSON.stringify({ behavior: "deny", message });
}

function errorName(error: unknown): string {
  return error instanceof Error ? error.name : "Error";
}

/** Submit and wait for the verdict; any failure denies (better refused than hanging). */
export async function requestVerdict(deps: BridgeDeps, toolName: string, toolInput: Record<string, unknown>): Promise<string> {
  let approvalId: number;
  try {
    // The session id lets the control plane attach the card to the right session/project.
    approvalId = (await deps.http.post({ tool_name: toolName, input: toolInput, session_id: deps.sessionId })).id;
  } catch (error) {
    return denyText(`审批通道不可达(提交失败:${errorName(error)}),已自动拒绝`);
  }
  try {
    const verdict = await deps.http.poll(approvalId, POLL_WAIT_SECONDS);
    return JSON.stringify({ behavior: verdict.behavior ?? "deny", message: verdict.message ?? "" });
  } catch (error) {
    return denyText(`审批通道不可达(等待裁决失败:${errorName(error)}),已自动拒绝`);
  }
}

export async function handleMessage(deps: BridgeDeps, request: JsonRpcMessage): Promise<void> {
  const { method, id } = request;
  const reply = (result: unknown): void => deps.send({ jsonrpc: "2.0", id, result });
  if (method === "initialize") {
    reply({
      protocolVersion: MCP_PROTOCOL_VERSION,
      capabilities: { tools: {} },
      serverInfo: { name: SERVER_NAME, version: SERVER_VERSION },
    });
  } else if (method === "tools/list") {
    reply({
      tools: [
        {
          name: TOOL_NAME,
          description: TOOL_DESCRIPTION,
          inputSchema: {
            type: "object",
            properties: { tool_name: { type: "string" }, input: { type: "object" } },
            required: ["tool_name"],
          },
        },
      ],
    });
  } else if (method === "tools/call") {
    const args = request.params?.arguments ?? {};
    const text = await requestVerdict(deps, args.tool_name ?? "", args.input ?? {});
    reply({ content: [{ type: "text", text }], isError: false });
  } else if (method && id !== undefined) {
    // Notifications (no id) get no reply; the Python bridge answered them with id null, which MCP clients may reject.
    reply({});
  }
}

/** Main loop: lines in, responses out, strictly sequential like the Python bridge. Bad JSON lines are skipped. */
export async function serve(lines: AsyncIterable<string>, deps: BridgeDeps): Promise<void> {
  for await (const raw of lines) {
    let request: JsonRpcMessage;
    try {
      request = JSON.parse(raw) as JsonRpcMessage;
    } catch {
      continue;
    }
    if (typeof request !== "object" || request === null) continue;
    await handleMessage(deps, request);
  }
}

/** Real HTTP over the node loopback tunnel. No token here: the control plane injects the bridge token. */
export function tunnelHttp(baseUrl: () => string): BridgeHttp {
  const approvals = (): string => `${baseUrl()}${APPROVALS_PATH}`;
  return {
    async post(body) {
      const response = await fetch(approvals(), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(POST_TIMEOUT_MS),
      });
      if (!response.ok) throw new Error(`approval submit failed with HTTP ${response.status}`);
      return (await response.json()) as { id: number };
    },
    async poll(approvalId, waitSeconds) {
      const response = await fetch(`${approvals()}/${approvalId}/verdict?wait=${waitSeconds}`, {
        signal: AbortSignal.timeout(waitSeconds * MS_PER_SECOND + POLL_EXTRA_TIMEOUT_MS),
      });
      if (!response.ok) throw new Error(`approval poll failed with HTTP ${response.status}`);
      return (await response.json()) as Verdict;
    },
  };
}
