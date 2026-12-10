/** 机器(open-workd)API 客户端:列表/详情/改名/改模型来源/吊销/复检/签发启动令牌。 */
import { getKey, NeedKeyError } from "@/lib/api"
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
