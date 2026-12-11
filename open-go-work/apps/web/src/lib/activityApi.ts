/** 会话活动(侧栏状态点数据口):哪些会话在运行、哪些在等审批,以 cc_session_id 为键。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { Activity } from "@/lib/sidebarModel"

export async function fetchSessionActivity(): Promise<Activity> {
  const res = await fetch("/api/session-activity", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as Activity
}
