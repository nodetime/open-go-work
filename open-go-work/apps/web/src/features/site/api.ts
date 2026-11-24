/** 站点(ADR-013)API 客户端:项目站点卡片 + 全局端口登记页共用。
 *  端点形状按实施计划 Task A4;API 未上线时调用方以错误态兜底。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { PortRegistryItem, SiteCreateIn, SiteItem } from "@/features/site/meta"

/** 统一发请求:带 key;401 抛 NeedKeyError;失败读 body 的 detail。 */
async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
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
    let msg = `HTTP ${res.status}`
    try {
      msg = ((await res.json()) as { detail?: string }).detail ?? msg
    } catch {
      /* 无 body 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

// ---------------------------------------------------------------- 项目站点
export function fetchSites(projectId: number): Promise<SiteItem[]> {
  return req<SiteItem[]>("GET", `/api/projects/${projectId}/sites`)
}

export function publishSite(projectId: number, body: SiteCreateIn): Promise<SiteItem> {
  return req<SiteItem>("POST", `/api/projects/${projectId}/sites`, body)
}

function siteAction(projectId: number, name: string, action: string): Promise<SiteItem> {
  return req<SiteItem>(
    "POST",
    `/api/projects/${projectId}/sites/${encodeURIComponent(name)}/${action}`
  )
}

export const pauseSite = (projectId: number, name: string) =>
  siteAction(projectId, name, "pause")
export const resumeSite = (projectId: number, name: string) =>
  siteAction(projectId, name, "resume")

/** 探活回执:后端 probe 端点回 {ok, site}(ok=false 时 site 已被标 dead)。 */
export interface ProbeResult {
  ok: boolean
  site: SiteItem
}

export function probeSite(projectId: number, name: string): Promise<ProbeResult> {
  return req<ProbeResult>(
    "POST",
    `/api/projects/${projectId}/sites/${encodeURIComponent(name)}/probe`
  )
}

export async function deleteSite(projectId: number, name: string): Promise<void> {
  await req<unknown>(
    "DELETE",
    `/api/projects/${projectId}/sites/${encodeURIComponent(name)}`
  )
}

// ---------------------------------------------------------------- 全局端口登记
export function fetchPortRegistry(): Promise<PortRegistryItem[]> {
  return req<PortRegistryItem[]>("GET", "/api/port-registry")
}

export async function releasePort(port: number): Promise<void> {
  await req<unknown>("DELETE", `/api/port-registry/${port}`)
}
