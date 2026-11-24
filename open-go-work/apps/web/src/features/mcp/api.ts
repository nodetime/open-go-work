/** MCP 域 API 客户端(2026-11-22 域收敛:收拢两版 McpCard 的内联 fetch,
 *  对齐 sitesApi/modelsApi 的 client 模式)。后端真身 domains/mcp/api/routes.py。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface McpServer {
  name: string
  title: string
  description: string
  transport: string
  status: "healthy" | "degraded"
  detail: string
  window_sec: number
  tools: { name: string; description: string }[]
}

export interface McpInfo {
  servers: McpServer[]
  recent: { tool_name: string; kind: string; status: string; at: number | null }[]
}

/** 拉服务清单;401 抛 NeedKeyError(全仓标准重登路径,2026-11-23 对齐),
 *  其余失败抛 Error——错误语义不吞,由卡片渲染一行错误态。 */
export async function fetchMcpInfo(): Promise<McpInfo> {
  const res = await fetch("/api/mcp", {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as McpInfo
}
