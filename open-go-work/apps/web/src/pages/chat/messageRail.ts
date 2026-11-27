/** 消息目录轨(MessageRail)的纯逻辑:零 React、零 DOM,可在 node:test 下直接跑。

 *  行为对标 Orca 的 native-chat viewport/rail(github.com/stablyai/orca,MIT);
 *  调研与设计见 deliver/2026-11-27-message-rail-design.md。 */
import type { Turn } from "../../lib/turns"

/** 轨上最多画多少根刻度;更长的对话均匀抽样 */
export const RAIL_MAX_TICKS = 20
export const RAIL_PREVIEW_MAX_CHARS = 200
export const RAIL_REPLY_MAX_CHARS = 160
/** 消息顶边进入滚动容器顶沿这么多像素以内,算「视口顶端所在的那条」 */
export const RAIL_FOLD_PX = 24
/** 距底不超过这么多像素算「已滚到底」,当前条取最后一条 */
export const RAIL_BOTTOM_PX = 48

export type RailItem = {
  /** 该条人类消息在 turns 数组里的下标,与气泡外层的 data-turn-idx 对应 */
  idx: number
  /** 消息对象本身:轨道用它记住「当前/悬停/聚焦的是哪条」——向上加载更早
   *  消息时序号整体后移,而对象引用不变 */
  turn: Turn
  /** 预览文本(空白压平后截断);空串表示只有附件 */
  text: string
  hasAttachments: boolean
  /** 紧随其后的 AI 回复预览;尚无回复为空串 */
  reply: string
}

/** 预览文本:换行与连续空白压成单空格,超长截断且不切开代理对(表情不被劈成半个)。 */
export function railPreviewText(text: string, maxChars = RAIL_PREVIEW_MAX_CHARS): string {
  const flat = text.replace(/\s+/g, " ").trim()
  if (flat.length <= maxChars) {
    return flat
  }
  const last = flat.charCodeAt(maxChars - 1)
  const end = last >= 0xd800 && last <= 0xdbff ? maxChars - 1 : maxChars
  return flat.slice(0, end).trimEnd()
}

/** 一条人类消息一个条目,按对话顺序;回复预览取数组里紧随其后的那条 AI 消息。 */
export function buildRailItems(turns: readonly Turn[]): RailItem[] {
  const items: RailItem[] = []
  turns.forEach((turn, idx) => {
    if (turn.role !== "user") {
      return
    }
    const next = turns[idx + 1]
    items.push({
      idx,
      turn,
      text: railPreviewText(turn.text),
      hasAttachments: (turn.attachments?.length ?? 0) > 0,
      reply: next?.role === "assistant" ? railPreviewText(next.text, RAIL_REPLY_MAX_CHARS) : "",
    })
  })
  return items
}

/**
 * 该画哪些刻度(返回条目下标,升序)。
 *
 * 不超过上限全画;超过则均匀抽样,并且两端必留。keep 里的刻度(当前条、悬停条、
 * 键盘聚焦条)一定要画出来——它不在抽样里时,挤掉离它最近的「非必留」刻度,
 * 所以总数不变,也不会让抽样误示对话的首尾。
 */
export function sampleTicks(
  count: number,
  keep: readonly number[] = [],
  maxTicks = RAIL_MAX_TICKS,
): number[] {
  if (count <= 0) {
    return []
  }
  if (maxTicks < 2) {
    return [0]
  }
  if (count <= maxTicks) {
    return Array.from({ length: count }, (_, i) => i)
  }
  const last = count - 1
  const sampled = new Set<number>()
  for (let slot = 0; slot < maxTicks; slot += 1) {
    sampled.add(Math.round((slot * last) / (maxTicks - 1)))
  }
  const kept = new Set<number>([0, last])
  for (const id of keep) {
    if (id >= 0 && id < count) {
      kept.add(id)
    }
  }
  for (const k of kept) {
    if (sampled.has(k)) {
      continue
    }
    sampled.add(k)
    let evict: number | null = null
    let distance = Number.POSITIVE_INFINITY
    for (const x of sampled) {
      const d = Math.abs(x - k)
      if (!kept.has(x) && d < distance) {
        evict = x
        distance = d
      }
    }
    if (evict !== null) {
      sampled.delete(evict)
    }
  }
  return [...sampled].sort((a, b) => a - b)
}

/**
 * 当前读到的是第几条(返回条目下标;没有条目为 null)。
 *
 * tops 是各条人类消息顶边相对滚动容器顶沿的偏移(已滚过为负)。已滚到底取最后
 * 一条;否则取顶边已到容器顶沿(RAIL_FOLD_PX 以内)的最后一条,都在下面时取第一条。
 */
export function findActiveTick(
  tops: readonly number[],
  box: { scrollTop: number; clientHeight: number; scrollHeight: number },
): number | null {
  if (tops.length === 0) {
    return null
  }
  if (box.scrollHeight - box.clientHeight - box.scrollTop <= RAIL_BOTTOM_PX) {
    return tops.length - 1
  }
  let active = 0
  for (let i = 0; i < tops.length; i += 1) {
    if (tops[i]! <= RAIL_FOLD_PX) {
      active = i
    }
  }
  return active
}
