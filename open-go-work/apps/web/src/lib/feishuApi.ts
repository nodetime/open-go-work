/** 飞书接入 API 客户端(/api/feishu/*)。服务端永不返回 app_secret。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { GroupScope } from "@/lib/feishuModel"

export interface FeishuInfo {
  bound: boolean
  app_id: string | null
  brand: string | null
  owner_open_id: string | null
  group_scope: GroupScope
  allowlist: string[]
  connection: string
  connection_error: string
}

export interface RegisterStatus {
  state: "idle" | "waiting" | "bound" | "expired" | "denied" | "error"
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

export const fetchFeishu = () => call<FeishuInfo>("GET", "/api/feishu")
export type RegisterMode = "create" | "existing"
export const startRegister = (mode: RegisterMode = "create", appId?: string) =>
  call<RegisterStatus>(
    "POST",
    `/api/feishu/register/start?mode=${mode}${appId ? `&app_id=${encodeURIComponent(appId)}` : ""}`,
  )
export const bindCredentials = (c: {
  app_id: string
  app_secret: string
  owner_open_id: string
  brand: "feishu" | "lark"
}) => call<FeishuInfo>("POST", "/api/feishu/credentials", c)
export const fetchRegisterStatus = () => call<RegisterStatus>("GET", "/api/feishu/register/status")
export const cancelRegister = () => call<RegisterStatus>("POST", "/api/feishu/register/cancel")
export const savePolicy = (group_scope: GroupScope, allowlist: string[]) =>
  call<FeishuInfo>("PATCH", "/api/feishu/policy", { group_scope, allowlist })
export interface VoiceCheck {
  state: "ok" | "quota" | "permission" | "other"
  detail: string
  hint: string
  permission_url: string
}
export const checkVoice = () => call<VoiceCheck>("POST", "/api/feishu/voice-check")
export const unbindFeishu = () => call<{ ok: boolean }>("DELETE", "/api/feishu")
