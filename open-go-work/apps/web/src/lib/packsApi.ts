/** 插件(技能包)API 客户端:目录 + 项目开通 + 详情(技能/指令/专家)。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface SkillPack {
  name: string
  title: string
  alias: string
  keywords: string[]
  always_on: boolean
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

async function mutate(url: string, method: "POST" | "DELETE"): Promise<void> {
  const res = await fetch(url, { method, headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

export function fetchPackCatalog(): Promise<SkillPack[]> {
  return getJson<SkillPack[]>("/api/packs")
}

export function fetchProjectPacks(projectId: number): Promise<SkillPack[]> {
  return getJson<SkillPack[]>(`/api/projects/${projectId}/packs`)
}

/** 给项目开通包;alwaysOn=true 时该项目每次执行都挂载。 */
export function grantPackToProject(
  projectId: number,
  pack: string,
  alwaysOn: boolean
): Promise<void> {
  return mutate(
    `/api/projects/${projectId}/packs?pack=${encodeURIComponent(pack)}&always_on=${alwaysOn}`,
    "POST"
  )
}

export function revokePackFromProject(projectId: number, pack: string): Promise<void> {
  return mutate(
    `/api/projects/${projectId}/packs?pack=${encodeURIComponent(pack)}`,
    "DELETE"
  )
}


export interface PackMember {
  name: string
  description: string
  body: string
}

export interface PackDetail {
  name: string
  description: string
  version: string
  skills: PackMember[]
  commands: PackMember[]
  agents: PackMember[]
  connectors?: PackMember[]
  has_hooks?: boolean
}

/** 插件详情:manifest + 三分结构(技能 Skill / 指令 Command / 专家 Agent)。 */
export async function fetchPackDetail(name: string): Promise<PackDetail> {
  const res = await fetch(`/api/packs/${encodeURIComponent(name)}/detail`, {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as PackDetail
}
