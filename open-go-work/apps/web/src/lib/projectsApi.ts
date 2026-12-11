/** 项目(控制平面)API 客户端。 */
import { getKey, NeedKeyError } from "@/lib/api"
import { ApiRequestError, parseApiError, type MachineRef } from "@/lib/machines"

export interface Project {
  id: number
  sender: string
  name: string
  cwd: string
  executor: string
  current: boolean
  pack_count: number
  has_session: boolean
  /** 归属节点;null/缺省 = 服务器项目 */
  node_id?: number | null
  machine?: MachineRef | null
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

async function post(url: string): Promise<Response> {
  const res = await fetch(url, { method: "POST", headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  return res
}

export function fetchProjects(sender?: string): Promise<Project[]> {
  const q = sender ? `?sender=${encodeURIComponent(sender)}` : ""
  return getJson<Project[]>(`/api/projects${q}`)
}

export interface CreateProjectOptions {
  /** 微信回信地址,可选(多租户:归属在租户,不在微信身份) */
  sender?: string
  /** 归属节点;缺省 = 服务器项目 */
  nodeId?: number
  /** 节点上的工作目录;可省略——后端自动拼 <第一个 work_dir>/<slug>,相对路径同理补全 */
  cwd?: string
}

/** 新建项目(e021 双名):slug=英文标识必填;name=中文显示名可选(缺省 pro-+slug)。
 *  409 machine_unavailable / remote_unsupported 等以 ApiRequestError 抛出(带 code)。 */
export async function createProject(
  slug: string,
  name: string,
  options: CreateProjectOptions = {},
): Promise<void> {
  const q = new URLSearchParams({ slug })
  if (name.trim()) q.set("name", name.trim())
  if (options.sender?.trim()) q.set("sender", options.sender.trim())
  if (options.nodeId != null) q.set("node_id", String(options.nodeId))
  if (options.cwd) q.set("cwd", options.cwd)
  const res = await post(`/api/projects?${q.toString()}`)
  if (!res.ok) {
    const parsed = parseApiError(await res.json().catch(() => null), res.status)
    throw new ApiRequestError(parsed, res.status)
  }
}

export async function selectProject(projectId: number, sender: string): Promise<void> {
  const res = await post(
    `/api/projects/${projectId}/select?sender=${encodeURIComponent(sender)}`
  )
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 删除项目(2026-12-11 开放):库内级联会话/消息;本地工作区挪回收站
 * (可找回),远端项目不碰机器文件。409 = 在途轮/站点未撤;400 = 默认项目。 */
export interface ProjectDeleted {
  deleted: {
    project: string
    sessions: number
    turns: number
    messages: number
    workspace_recycled_to: string | null
  }
}
export async function deleteProject(projectId: number): Promise<ProjectDeleted> {
  const res = await fetch(`/api/projects/${projectId}`, {
    method: "DELETE",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as ProjectDeleted
}

/** 项目级 CC 计划目录:读(空=用全局 fallback)。 */
export function fetchPlanDir(
  projectId: number,
): Promise<{ plan_dir: string; fallback: string }> {
  return getJson(`/api/projects/${projectId}/plan-dir`)
}

/** 写计划目录(相对项目根;空串=清除回退全局);非法路径后端 422。 */
export async function savePlanDir(
  projectId: number,
  planDir: string,
): Promise<{ ok: boolean; plan_dir: string }> {
  const res = await fetch(`/api/projects/${projectId}/plan-dir`, {
    method: "PUT",
    headers: { "X-Admin-Key": getKey(), "Content-Type": "application/json" },
    body: JSON.stringify({ plan_dir: planDir }),
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as { ok: boolean; plan_dir: string }
}

export interface ObservabilityState {
  available: boolean
  enabled: boolean
  langfuse_project: string | null
  url: string | null
}

export function fetchObservability(projectId: number): Promise<ObservabilityState> {
  return getJson<ObservabilityState>(`/api/projects/${projectId}/observability`)
}

export async function toggleObservability(
  projectId: number, enabled: boolean
): Promise<ObservabilityState> {
  const res = await fetch(`/api/projects/${projectId}/observability`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
    body: JSON.stringify({ enabled }),
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  return (await res.json()) as ObservabilityState
}

/** 一键删除:Langfuse 项目 + 密钥 + env 段全链清除(可重开)。 */
export async function deleteObservability(
  projectId: number
): Promise<ObservabilityState> {
  const res = await fetch(`/api/projects/${projectId}/observability`, {
    method: "DELETE",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  return (await res.json()) as ObservabilityState
}

// ---- 项目模板(2026-12-11 文件化:控制面是真源,更新不动代码) ----
export interface ProjectTemplate {
  id: string
  body: string
}

export interface TemplateSaveResult {
  ok: boolean
  id: string
  has_placeholder: boolean
  preview: string
}

export function fetchProjectTemplates(): Promise<{ templates: ProjectTemplate[] }> {
  return getJson<{ templates: ProjectTemplate[] }>("/api/project-templates")
}

export async function saveProjectTemplate(
  id: string,
  body: string,
): Promise<TemplateSaveResult> {
  const res = await fetch(`/api/project-templates/${encodeURIComponent(id)}`, {
    method: "PUT",
    headers: { "X-Admin-Key": getKey(), "Content-Type": "application/json" },
    body: JSON.stringify({ body }),
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  return (await res.json()) as TemplateSaveResult
}

/** 刷新项目模板:三流目录补齐 + AGENTS.md 覆盖重推(远端机器须在线)。 */
export async function reseedProjectTemplate(projectId: number): Promise<{
  ok: boolean
  template: string
}> {
  const res = await post(`/api/projects/${projectId}/reseed-template`)
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  return (await res.json()) as { ok: boolean; template: string }
}
