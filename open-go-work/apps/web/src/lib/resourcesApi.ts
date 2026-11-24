/** 会话资源 API 客户端(资源监测:D1 该会话 CC 进程树)。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface ProcRow {
  pid: number
  cmd: string
  cpu: number
  mem_mb: number
}

export interface SessionResources {
  active: boolean
  cpu_pct?: number
  rss_mb?: number
  procs?: ProcRow[]
  last?: Omit<SessionResources, "last"> | null
}

export async function fetchSessionResources(sessionId: number): Promise<SessionResources> {
  const res = await fetch(`/api/sessions/${sessionId}/resources`, {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as SessionResources
}
