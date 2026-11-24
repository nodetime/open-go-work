/** 项目可用指令 API:挂载插件包的 CC 指令清单(发送用全名 /包:指令)。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface CommandItem {
  name: string // 指令:包:指令全名或项目短名;技能:技能名
  pack: string // "" = 项目工作区自带
  description: string
  kind?: string // command(默认)| skill(# 点名)
}

/** 项目可用指令(headless 下 CC 只认 包:指令 全名,这里直接给可发送形态)。 */
export async function fetchCommands(projectId: number): Promise<CommandItem[]> {
  const res = await fetch(`/api/projects/${projectId}/commands`, {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as CommandItem[]
}
