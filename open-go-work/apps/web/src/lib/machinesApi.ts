/** 机器(open-workd)API 客户端:列表/详情/改名/改模型来源/吊销/复检/签发启动令牌。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { EnrollJobBody, EnrollJobView } from "@/lib/enrollJob"
import {
  ApiRequestError,
  parseApiError,
  type EnrollLabel,
  type Machine,
  type MachineDetail,
  type ModelSource,
} from "@/lib/machines"

const BASE = "/api/open-workd"

export interface EnrollToken {
  token: string
  expires_at: string
}

export interface MachinePatch {
  name?: string
  label?: EnrollLabel
  model_source?: ModelSource
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: {
      "X-Admin-Key": getKey(),
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    const parsed = parseApiError(await res.json().catch(() => null), res.status)
    throw new ApiRequestError(parsed, res.status)
  }
  return (await res.json()) as T
}

export const fetchMachines = () => call<Machine[]>("GET", `${BASE}/machines`)

export const fetchMachine = (id: string) =>
  call<MachineDetail>("GET", `${BASE}/machines/${encodeURIComponent(id)}`)

export const patchMachine = (nodeId: string, patch: MachinePatch) =>
  call<MachineDetail>("PATCH", `${BASE}/machines/${encodeURIComponent(nodeId)}`, patch)

export const revokeMachine = (nodeId: string) =>
  call<MachineDetail>("POST", `${BASE}/machines/${encodeURIComponent(nodeId)}/revoke`)

export const issueEnrollToken = (name: string) =>
  call<EnrollToken>("POST", `${BASE}/enroll-tokens`, { name })

export const assessMachine = (nodeId: string) =>
  call<unknown>("POST", `${BASE}/nodes/${encodeURIComponent(nodeId)}/assess`)

/** 一键接入(SSH):发起任务 / 轮询进度 / 取消。凭据只在 POST 请求体里出现一次。 */
export const startEnrollJob = (body: EnrollJobBody) => call<{ job_id: string }>("POST", `${BASE}/enroll-jobs`, body)

export const fetchEnrollJob = (jobId: string) => call<EnrollJobView>("GET", `${BASE}/enroll-jobs/${encodeURIComponent(jobId)}`)

export const cancelEnrollJob = (jobId: string) =>
  call<{ cancelled: boolean }>("POST", `${BASE}/enroll-jobs/${encodeURIComponent(jobId)}/cancel`)

/** 整体替换用户标签(服务器与节点都能打;吊销的机器只读)。 */
export const setMachineTags = (machineId: string, tags: string[]) =>
  call<MachineDetail>("PUT", `${BASE}/machines/${encodeURIComponent(machineId)}/tags`, { tags })


// ---- 远端 CC 升级(2026-12-12:控制面一键升级节点 Claude Code) ----
export async function fetchClaudeLatest(): Promise<string | null> {
  const res = await fetch("/api/open-workd/claude-latest", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) return null
  return (await res.json()).latest ?? null
}

export type ClaudeInstallKind = "none" | "managed" | "npm_global" | "native" | "unknown"

export interface ClaudeUpgradeJob {
  state: "running" | "done" | "failed"
  started_at_ms: number
  finished_at_ms: number | null
  lines: string[]
  lines_total: number
  before_version: string | null
  after_version: string | null
  changed: boolean
  error: string | null
}

/** 节点上的 Claude Code 实况。source=node 是节点实时查询;assessment 是节点离线/程序过旧时
 *  回落的体检记录(只有版本);none 是两者都没有。 */
export interface ClaudeInfo {
  source: "node" | "assessment" | "none"
  online: boolean
  found: boolean | null
  command: string
  bin: string | null
  version: string | null
  install_kind: ClaudeInstallKind | null
  prefix: string | null
  job: ClaudeUpgradeJob | null
}

export function fetchClaudeInfo(machineId: string): Promise<ClaudeInfo> {
  const res = fetch(`/api/open-workd/machines/${encodeURIComponent(machineId)}/claude`, {
    headers: { "X-Admin-Key": getKey() },
  })
  return res.then(async (r) => {
    if (r.status === 401) throw new NeedKeyError()
    if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `HTTP ${r.status}`)
    return (await r.json()) as ClaudeInfo
  })
}

export type ClaudeUpgradeEvent =
  | { type: "start"; before: string | null; found: boolean; install_kind: ClaudeInstallKind | null; bin: string | null }
  | { type: "log"; line: string }
  | { type: "done"; before: string | null; after: string | null; changed: boolean }
  | { type: "error"; message: string }

/** 发起节点上的安装/升级并跟随进度(ndjson 一行一事件),返回终态事件。
 *  任务在节点后台跑:浏览器断开不打断;重复发起返回同一个任务。 */
export async function upgradeClaudeStream(
  machineId: string,
  onEvent: (e: ClaudeUpgradeEvent) => void,
): Promise<ClaudeUpgradeEvent> {
  const res = await fetch(
    `/api/open-workd/machines/${encodeURIComponent(machineId)}/upgrade-claude`,
    { method: "POST", headers: { "X-Admin-Key": getKey() } },
  )
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  }
  const reader = res.body?.getReader()
  if (!reader) throw new Error("浏览器不支持流式读取")
  const decoder = new TextDecoder()
  let buf = ""
  let last: ClaudeUpgradeEvent = { type: "error", message: "连接中断" }
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (!line) continue
      try {
        last = JSON.parse(line) as ClaudeUpgradeEvent
        onEvent(last)
      } catch {
        /* 半行/坏行丢弃 */
      }
    }
  }
  return last
}
