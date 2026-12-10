/** 租户域 API 客户端(多租户 P0):orgs/plans,与 api.ts 的 getJson 同款
 *  鉴权(cookie session ∥ X-Admin-Key 双轨,fetch 同源自带 cookie)。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface Ovr {
  max_members: number | null
  max_projects: number | null
  max_concurrent_turns: number | null
  monthly_tokens: number | null
}

export interface OrgItem {
  id: number
  name: string
  slug: string
  plan_id: number | null
  is_personal: boolean
  enabled: boolean
  members: number
  projects: number
  ovr: Ovr
}

export interface PlanItem {
  id: number
  name: string
  price_monthly: number
  max_members: number
  max_projects: number
  max_concurrent_turns: number
  monthly_token_quota: number
}

export interface OrgMember {
  user_id: number
  username: string
  display_name: string
  role: string
  is_superadmin: boolean
  providers: string[]
}

export interface OrgDetail {
  org: {
    id: number
    name: string
    slug: string
    is_personal: boolean
    enabled: boolean
    owner_user_id: number
    ovr: Ovr
  }
  plan: PlanItem | null
  members: OrgMember[]
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Admin-Key": getKey(),
      ...(init?.headers ?? {}),
    },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch { /* 无 body 退状态码 */ }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

export function fetchOrgs(): Promise<{ orgs: OrgItem[] }> {
  return req("/api/orgs")
}

export function fetchOrg(slug: string): Promise<OrgDetail> {
  return req(`/api/orgs/${encodeURIComponent(slug)}`)
}

export function fetchPlans(): Promise<{ plans: PlanItem[] }> {
  return req("/api/plans")
}

export function createOrg(body: { name: string; slug?: string; plan_name?: string }) {
  return req<{ org: { id: number; slug: string } }>("/api/orgs", {
    method: "POST", body: JSON.stringify(body) })
}

export function patchOrg(slug: string, body: Record<string, unknown>) {
  return req<{ ok?: boolean }>(`/api/orgs/${encodeURIComponent(slug)}`, {
    method: "PATCH", body: JSON.stringify(body) })
}

export function addMember(slug: string, body: {
  username: string; password: string; display_name?: string; role: string }) {
  return req(`/api/orgs/${encodeURIComponent(slug)}/members`, {
    method: "POST", body: JSON.stringify(body) })
}

export function setMemberRole(slug: string, userId: number, role: string) {
  return req(`/api/orgs/${encodeURIComponent(slug)}/members/${userId}`, {
    method: "PATCH", body: JSON.stringify({ role }) })
}

export function removeMember(slug: string, userId: number) {
  return req(`/api/orgs/${encodeURIComponent(slug)}/members/${userId}`, {
    method: "DELETE" })
}

/** 重置成员密码为默认值 123456(平台管理员找回入口)。 */
export function resetMemberPassword(slug: string, userId: number) {
  return req<{ ok: boolean; password: string }>(
    `/api/orgs/${encodeURIComponent(slug)}/members/${userId}/reset-password`,
    { method: "POST" })
}
