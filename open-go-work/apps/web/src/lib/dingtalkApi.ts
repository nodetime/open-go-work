/** 钉钉接入 API 客户端(/api/dingtalk/*)。服务端永不返回 client_secret。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { GroupScope } from "@/lib/feishuModel"

export interface DingtalkInfo {
  bound: boolean
  client_id: string | null
  group_scope: GroupScope
  allowlist: string[]
  connection: string
  connection_error: string
}

export interface DingtalkRegisterStatus {
  state: "idle" | "waiting" | "bound" | "expired" | "failed" | "error"
  qr_url: string | null
  qr_image: string | null
  expires_in: number | null
  error: string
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
    const detail = (await res.json().catch(() => null))?.detail
    throw new Error(typeof detail === "string" ? detail : `HTTP ${res.status}`)
  }
  return (await res.json()) as T
}

export const fetchDingtalk = () => call<DingtalkInfo>("GET", "/api/dingtalk")
export const startDingtalkRegister = () => call<DingtalkRegisterStatus>("POST", "/api/dingtalk/register/start")
export const fetchDingtalkRegisterStatus = () =>
  call<DingtalkRegisterStatus>("GET", "/api/dingtalk/register/status")
export const cancelDingtalkRegister = () => call<DingtalkRegisterStatus>("POST", "/api/dingtalk/register/cancel")
export const saveDingtalkPolicy = (group_scope: GroupScope, allowlist: string[]) =>
  call<DingtalkInfo>("PATCH", "/api/dingtalk/policy", { group_scope, allowlist })
export const bindDingtalkCredentials = (client_id: string, client_secret: string) =>
  call<DingtalkInfo>("POST", "/api/dingtalk/credentials", { client_id, client_secret })
export const unbindDingtalk = () => call<{ ok: boolean }>("DELETE", "/api/dingtalk")
