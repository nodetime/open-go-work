/** 热审批 API 客户端:桥提交的 CC 权限/计划/提问,前端裁决。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface ApprovalItem {
  id: number
  kind: "plan" | "question" | "permission"
  tool_name: string
  input: Record<string, unknown>
  status: "pending" | "approved" | "denied" | "timeout"
  verdict: string | null
  created_at: number
  decided_at: number | null
}

async function send<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: {
      "X-Admin-Key": getKey(),
      ...(body != null ? { "Content-Type": "application/json" } : {}),
    },
    body: body != null ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

/** 审批队列(pending 在前;已决留最近几条作反馈)。 */
export function listApprovals(
  sessionId?: string | null,
): Promise<{ approvals: ApprovalItem[] }> {
  // ADR-016 D2:带会话锚点只拉自己的审批(治串卡);空=全局(控制台视角)
  const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""
  return send<{ approvals: ApprovalItem[] }>("GET", `/api/approvals${q}`)
}

/** 裁决:allow / deny / answer(代答,message 为用户选择)。 */
export function decideApproval(
  id: number,
  verdict: "allow" | "deny" | "answer",
  message = "",
): Promise<{ ok: boolean; status: string }> {
  return send("POST", `/api/approvals/${id}/decide`, { verdict, message })
}
