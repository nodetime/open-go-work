/** 轮次过程叙事(纯函数):把一轮的步骤流组装成「中途的话 / 思考 / 工具组 / 错误」叙事项。
 *
 *  服务端只给事实(步骤、毫秒时刻、配对 ref、失败标记),怎么分组、去重、汇总是呈现决策,
 *  集中在这里,便于单测与迭代。只允许 import type:node --test 剥掉类型即可直接运行。 */
import type { TurnStep } from "./sessionsApi"

export interface StoryCounts {
  commands: number
  files: number
  searches: number
  agents: number
  approvals: number
  others: number
}

export interface StoryCall {
  use: TurnStep
  result?: TurnStep
  /** item_class,缺省 other */
  cls: string
  /** 结果时刻 - 调用时刻(秒);缺结果或时刻不可解析为 null */
  durSec: number | null
  failed: boolean
}

export type GroupRow =
  | { type: "call"; call: StoryCall }
  | { type: "thinking"; step: TurnStep; durSec: number | null }
  | { type: "other"; step: TurnStep }

export type StoryItem =
  | { type: "narration"; key: string; text: string }
  | { type: "thinking"; key: string; step: TurnStep; durSec: number | null }
  | { type: "tools"; key: string; rows: GroupRow[]; counts: StoryCounts; failed: number; pending: number }
  | { type: "error"; key: string; text: string }

type ToolsItem = Extract<StoryItem, { type: "tools" }>

const EMPTY_COUNTS: StoryCounts = { commands: 0, files: 0, searches: 0, agents: 0, approvals: 0, others: 0 }

/** item_class -> 计数字段;未登记的类(含 other)一律算「使用工具」 */
const CLASS_FIELD: Record<string, keyof StoryCounts> = {
  command_execution: "commands",
  file_change: "files",
  search: "searches",
  subagent: "agents",
  approval: "approvals",
}

const SUMMARY_LABELS: ReadonlyArray<readonly [keyof StoryCounts, (n: number) => string]> = [
  ["commands", (n) => `运行 ${n} 条命令`],
  ["files", (n) => `改了 ${n} 个文件`],
  ["searches", (n) => `搜索 ${n} 次`],
  ["agents", (n) => `派了 ${n} 个子代理`],
  ["approvals", (n) => `向你确认 ${n} 次`],
  ["others", (n) => `使用 ${n} 个工具`],
]

/** 只认 ISO:旧服务端的「MM-DD HH:MM」交给浏览器宽松解析会得出错误年份 */
const ISO_PREFIX = /^\d{4}-\d{2}-\d{2}T/

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v)
}

/** to - from 的秒数;任一端缺失、非 ISO、坏值或为负给 null。 */
export function secondsBetween(from?: string | null, to?: string | null): number | null {
  if (!from || !to || !ISO_PREFIX.test(from) || !ISO_PREFIX.test(to)) return null
  const diff = (Date.parse(to) - Date.parse(from)) / 1000
  return Number.isFinite(diff) && diff >= 0 ? diff : null
}

/** 时长:不足 1 秒「<1s」,不足 60 秒「Ns」,否则「XmYs」;先取整再分段,59.6 秒不会显示成「60s」。 */
export function fmtDur(sec: number): string {
  if (sec < 1) return "<1s"
  const whole = Math.round(sec)
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m${whole % 60}s`
}

/** 调用入参:服务端给的是美化后的裸入参,旧数据可能包在 input 里,两种都认;坏 JSON(截断)给 null。 */
export function callInput(step: TurnStep): Record<string, unknown> | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(step.payload || "{}")
  } catch {
    return null // 截断成坏 JSON:调用方退回 step.text 摘要
  }
  if (!isRecord(parsed)) return null
  return isRecord(parsed.input) ? parsed.input : parsed
}

function filePath(use: TurnStep): string {
  const inp = callInput(use)
  const path = inp?.file_path ?? inp?.notebook_path
  return typeof path === "string" && path ? path : use.text
}

function countCalls(calls: readonly StoryCall[]): StoryCounts {
  const counts = { ...EMPTY_COUNTS }
  const files = new Set<string>()
  for (const call of calls) {
    const field = CLASS_FIELD[call.cls] ?? "others"
    if (field === "files") files.add(filePath(call.use))
    else counts[field] += 1
  }
  counts.files = files.size
  return counts
}

function callsIn(item: ToolsItem): StoryCall[] {
  return item.rows.flatMap((row) => (row.type === "call" ? [row.call] : []))
}

/** 汇总文案:非零项按固定顺序用「 · 」连接;全零给空串。 */
export function summaryText(c: StoryCounts): string {
  return SUMMARY_LABELS.filter(([field]) => c[field] > 0)
    .map(([field, label]) => label(c[field]))
    .join(" · ")
}

/** 整轮汇总:所有工具组的调用合并重算(文件按路径全局去重,不是各组相加)。 */
export function storyCounts(items: readonly StoryItem[]): StoryCounts {
  return countCalls(items.flatMap((item) => (item.type === "tools" ? callsIn(item) : [])))
}

/** 步骤流 -> 叙事项(规则见 spec 6.1):
 *  - text 是中途的话,关闭当前工具组;error 同样关组并单列;
 *  - 相邻工具调用成一组,组内可夹思考;未知 kind 作组内普通行;
 *  - tool_result 按 ref 配对;没有 ref 时按顺序挂到本组最早一个还没结果的调用;有 ref 却配不上
 *    (调用在事件窗口之外)作组内普通行,不按顺序硬配,免得挂错;
 *  - 结束(done)时,末尾连续被最终回答包含的话就是回答本身,从叙事里去掉;执行中一律保留。 */
export function buildStory(
  steps: readonly TurnStep[],
  opts: { startAt?: string; done: boolean; answer: string },
): StoryItem[] {
  const items: StoryItem[] = []
  const byRef = new Map<string, StoryCall>()
  // 组状态只在循环体里直接赋值:闭包里改写的 let 不进 TS 控制流,会被收窄成 null
  let group: ToolsItem | null = null
  let waiting: StoryCall[] = [] // 本组还没配上结果、也没有 ref 可配的调用(顺序兜底用)
  let prevAt: string | null = opts.startAt ?? null

  const newGroup = (seq: number): ToolsItem => {
    const created: ToolsItem = {
      type: "tools", key: `g-${seq}`, rows: [], counts: { ...EMPTY_COUNTS }, failed: 0, pending: 0,
    }
    items.push(created)
    return created
  }

  for (const step of steps) {
    if (step.kind === "text" || step.kind === "error") {
      group = null
      waiting = []
      if (step.kind === "error") items.push({ type: "error", key: `e-${step.seq}`, text: step.text })
      else if (step.text.trim()) items.push({ type: "narration", key: `n-${step.seq}`, text: step.text })
    } else if (step.kind === "thinking") {
      const durSec = secondsBetween(prevAt, step.at)
      if (group) group.rows.push({ type: "thinking", step, durSec })
      else items.push({ type: "thinking", key: `t-${step.seq}`, step, durSec })
    } else if (step.kind === "tool_use") {
      const call: StoryCall = { use: step, cls: step.item_class || "other", durSec: null, failed: false }
      group ??= newGroup(step.seq)
      group.rows.push({ type: "call", call })
      if (step.ref) byRef.set(step.ref, call)
      else waiting.push(call)
    } else if (step.kind === "tool_result") {
      const call = step.ref ? byRef.get(step.ref) : waiting[0]
      if (call && !call.result) {
        call.result = step
        call.durSec = secondsBetween(call.use.at, step.at)
        call.failed = step.is_error === true
        waiting = waiting.filter((c) => c !== call)
      } else {
        group ??= newGroup(step.seq)
        group.rows.push({ type: "other", step })
      }
    } else {
      group ??= newGroup(step.seq)
      group.rows.push({ type: "other", step })
    }
    if (step.at) prevAt = step.at
  }

  for (const item of items) {
    if (item.type !== "tools") continue
    const calls = callsIn(item)
    item.counts = countCalls(calls)
    item.failed = calls.filter((c) => c.failed).length
    item.pending = calls.filter((c) => !c.result).length
  }
  if (opts.done) {
    while (items.length > 0) {
      const last = items[items.length - 1]
      if (last.type !== "narration" || !opts.answer.includes(last.text.trim())) break
      items.pop()
    }
  }
  return items
}
