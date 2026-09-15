/** 技能包 API 客户端(挂在 api.ts 的 key 管理上,保持独立文件避免单文件膨胀)。 */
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

export function fetchPacks(): Promise<SkillPack[]> {
  return getJson<SkillPack[]>("api/packs")
}

/** 给联系人开通包;alwaysOn=true 时每次执行都挂载。 */
export async function grantPack(
  sender: string,
  pack: string,
  alwaysOn: boolean
): Promise<void> {
  const res = await fetch(
    `api/contacts/${encodeURIComponent(sender)}/packs` +
      `?pack=${encodeURIComponent(pack)}&always_on=${alwaysOn}`,
    { method: "POST", headers: { "X-Admin-Key": getKey() } }
  )
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}
