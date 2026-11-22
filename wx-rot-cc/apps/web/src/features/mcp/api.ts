/** MCP 域 API 客户端(2026-11-22 域收敛:收拢两版 McpCard 的内联 fetch,
 *  对齐 sitesApi/modelsApi 的 client 模式)。后端真身 domains/mcp/api/routes.py。 */
import { getKey } from "@/lib/api"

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

/** 拉服务清单;失败返回 null(卡片停在「加载中…」,与域收敛前行为一致)。 */
export async function fetchMcpInfo(): Promise<McpInfo | null> {
  try {
    const res = await fetch("/api/mcp", {
      headers: { "X-Admin-Key": getKey() },
    })
    return res.ok ? ((await res.json()) as McpInfo) : null
  } catch {
    return null
  }
}
