/** 机器标签纯函数:输入校验、收集、筛选、切换、行内折叠。
 *  规则与后端 domain/machine_tags.py 一致;不 import React/fetch,tests/machineTags.test.ts 直测。 */
import type { Machine } from "./machines.ts"

export const MAX_USER_TAGS = 10
const TAG_PATTERN = /^[a-z0-9][a-z0-9._-]{0,31}$/
const TAG_FORMAT_HINT = "标签只能用小写字母、数字、点、下划线、短横线(1-32 位,以字母或数字开头)"

export type TagInput = { ok: true; tag: string } | { ok: false; error: string }

/** 校验用户输入的一个标签:先规范化(去空白、转小写),再依次查格式、重复、与系统标签重名、数量上限。 */
export function parseTagInput(raw: string, existing: readonly string[], system: readonly string[]): TagInput {
  const tag = raw.trim().toLowerCase()
  if (tag === "") return { ok: false, error: "请输入标签" }
  if (!TAG_PATTERN.test(tag)) return { ok: false, error: TAG_FORMAT_HINT }
  if (existing.includes(tag)) return { ok: false, error: "已有这个标签" }
  if (system.includes(tag)) return { ok: false, error: "系统已提供这个标签,不用重复添加" }
  if (existing.length >= MAX_USER_TAGS) return { ok: false, error: `每台机器最多 ${MAX_USER_TAGS} 个标签` }
  return { ok: true, tag }
}

export interface TagOption {
  tag: string
  system: boolean
  /** 带这个标签的机器数 */
  count: number
}

/** 汇总所有机器上出现过的标签:用户标签在前(按机器数降序、同数按名称),系统标签在后(同理)。 */
export function collectTags(machines: readonly Machine[]): TagOption[] {
  const counts = new Map<string, { system: boolean; count: number }>()
  for (const m of machines) {
    const seen = new Set<string>()
    for (const [tags, system] of [
      [m.tags ?? [], false],
      [m.system_tags ?? [], true],
    ] as const) {
      for (const tag of tags) {
        if (seen.has(tag)) continue
        seen.add(tag)
        const current = counts.get(tag)
        // 同名标签只会出现在不同机器上(后端拒绝同一台机器重名);列表里按用户标签展示
        counts.set(tag, { system: (current?.system ?? true) && system, count: (current?.count ?? 0) + 1 })
      }
    }
  }
  const options = [...counts].map(([tag, v]) => ({ tag, system: v.system, count: v.count }))
  return options.sort(
    (a, b) => Number(a.system) - Number(b.system) || b.count - a.count || a.tag.localeCompare(b.tag),
  )
}

/** 保留同时带有所有已选标签的机器(用户标签与系统标签一起匹配);没选 = 不筛。 */
export function filterByTags(machines: readonly Machine[], selected: readonly string[]): Machine[] {
  if (selected.length === 0) return [...machines]
  return machines.filter((m) => {
    const owned = new Set([...(m.tags ?? []), ...(m.system_tags ?? [])])
    return selected.every((tag) => owned.has(tag))
  })
}

export function toggleTag(selected: readonly string[], tag: string): string[] {
  return selected.includes(tag) ? selected.filter((t) => t !== tag) : [...selected, tag]
}

/** 行内只放前几个,其余折成「+n」,避免标签多时撑乱列表。 */
export function visibleTags(tags: readonly string[], limit: number): { shown: string[]; hidden: number } {
  return { shown: tags.slice(0, limit), hidden: Math.max(0, tags.length - limit) }
}
