/** 项目(控制平面)API 客户端。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface Project {
  id: number
  sender: string
  name: string
  cwd: string
  executor: string
  current: boolean
  pack_count: number
  has_session: boolean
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
  return getJson<Project[]>(`api/projects${q}`)
}

export async function createProject(sender: string, name: string): Promise<void> {
  const res = await post(
    `api/projects?sender=${encodeURIComponent(sender)}&name=${encodeURIComponent(name)}`
  )
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

export async function selectProject(projectId: number, sender: string): Promise<void> {
  const res = await post(
    `api/projects/${projectId}/select?sender=${encodeURIComponent(sender)}`
  )
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}
