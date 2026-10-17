/** Web 版 /plan API 客户端:同步出方案 → 按钮审批 → 轮询终态。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface PlanItem {
  id: number
  status: string // pending / running / done / failed / cancelled / expired / superseded
  plan_text: string
  result: string
  session_id: string | null
  /** 聊天线库 id(create 响应专带):未选会话发起时锚定它,事件轮询才启动 */
  chat_session_id?: number | null
}

export interface PlanCreateBody {
  project_id: number
  session_id?: number
  text: string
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

/** 出方案(只读 plan 模式,同步等 CC);返回 pending 方案。 */
export function createPlan(body: PlanCreateBody): Promise<PlanItem> {
  return send<PlanItem>("POST", "/api/plans", body)
}

/** 批准:后台 resume 同会话执行;返回 running 方案,终态靠轮询。 */
export function approvePlan(id: number): Promise<PlanItem> {
  return send<PlanItem>("POST", `/api/plans/${id}/approve`)
}

/** 取消:仅 pending 可(running 后端 409)。 */
export function cancelPlan(id: number): Promise<PlanItem> {
  return send<PlanItem>("POST", `/api/plans/${id}/cancel`)
}

/** 轮询:终态(done/failed)时 result 带执行结果。 */
export function getPlan(id: number): Promise<PlanItem> {
  return send<PlanItem>("GET", `/api/plans/${id}`)
}
