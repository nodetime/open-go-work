/** 定时任务 API 客户端:任务 CRUD + 启停 + 执行历史。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface CronJobItem {
  id: number
  name: string
  cron: string
  cron_hint: string
  prompt: string
  packs: string[]
  kind: string // prompt=云端智能体指令 / script=受控脚本(prompt 为脚本名)
  enabled: boolean
  last_run_at: string | null
  next_run_at: string | null
}

export interface CronRunItem {
  id: number
  job_id: number
  status: string // running / ok / failed
  started_at: string
  finished_at: string | null
  output: string
  error: string
}

export interface CronCreateBody {
  name: string
  cron: string
  prompt: string
  packs?: string[]
  kind?: string // 缺省 prompt;script 时 prompt 填脚本名
}

export interface ScriptItem {
  name: string
  doc: string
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
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(detail?.detail?.[0]?.msg ?? detail?.detail ?? `HTTP ${res.status}`)
  }
  return (await res.json()) as T
}

export const listJobs = () => send<CronJobItem[]>("GET", "/api/schedule")

/** 可绑定的受控脚本(登记脚本任务时的下拉源)。 */
export const listScripts = () => send<ScriptItem[]>("GET", "/api/schedule/scripts")

export const createJob = (body: CronCreateBody) =>
  send<CronJobItem>("POST", "/api/schedule", body)

/** 编辑任务(prompt 二次修改/改名/改 cron/换包换类型):改完服务端重装调度。 */
export const updateJob = (id: number, body: CronCreateBody) =>
  send<CronJobItem>("PUT", `/api/schedule/${id}`, body)

export const toggleJob = (id: number, enabled: boolean) =>
  send<CronJobItem>("POST", `/api/schedule/${id}/toggle`, { enabled })

export const deleteJob = (id: number) =>
  send<{ ok: boolean }>("DELETE", `/api/schedule/${id}`)

export const listRuns = (id: number) =>
  send<CronRunItem[]>("GET", `/api/schedule/${id}/runs`)

/** 立即执行一次(后台跑,历史照落)。 */
export const runNow = (id: number) =>
  send<{ ok: boolean; msg: string }>("POST", `/api/schedule/${id}/run`)
