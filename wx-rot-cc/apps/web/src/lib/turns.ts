/** 轮次合并(从 ChatPage 抽出可测):乐观 turn 与服务端轮的接管协议。
 *
 * 数据形态三种:服务端轮(带 turnNo,事件流)、本地乐观 turn(无 turnNo:
 * 发送中的 user / plan 卡片)、legacy 转录(无轮号无步骤)。合并原则:
 * 引用稳定(未变轮保留旧引用,memo 边界跳过重绘)+ 在途保护(服务端
 * 未回显前乐观段不被轮询顶掉)+ plan 重挂(卡片对象不因接管消失)。
 */
import type { PlanItem } from "./plansApi"
import type { TurnStep } from "./sessionsApi"

export interface Turn {
  role: "user" | "assistant"
  text: string
  duration?: number
  at?: string // 发生时刻(ISO):署名行显示;历史带转录 ts,本地发送取本机
  plan?: PlanItem // 方案卡片(/plan):状态随轮询更新
  deliveries?: { channel: string; status: string; delivered_at?: string | null }[] // IM 送达回执(历史注入)
  steps?: TurnStep[] // 中间过程(事件流):折叠条展开(duration 兼轮耗时)
  turnNo?: number // 轮号(事件流会话):增量合并的对齐键
  executing?: boolean // 进行中轮(事件流已有步骤、回复未落):渲染执行区
  attachments?: string[] // 轮附件路径(结构化,ADR-009):时间线缩略图数据源
}

interface _Seg {
  turnNo: number
  turns: Turn[]
}

/** 压平为段:一段 = 前导 user 们 + 收尾 assistant(轮的自然形态)。 */
function _segments(arr: Turn[]): _Seg[] {
  const segs: _Seg[] = []
  let pending: Turn[] = []
  for (const t of arr) {
    if (t.role === "assistant") {
      segs.push({ turnNo: t.turnNo ?? -segs.length - 1, turns: [...pending, t] })
      pending = []
    } else {
      pending.push(t)
    }
  }
  return segs // 尾部无 assistant 的 pending(纯乐观 user)由 mergeTurns 单独兜底
}

function _sameSeg(a: _Seg, b: _Seg): boolean {
  const [ua, aa] = [a.turns[0], a.turns[a.turns.length - 1]]
  const [ub, ab] = [b.turns[0], b.turns[b.turns.length - 1]]
  return (
    ua?.text === ub?.text &&
    aa.text === ab.text &&
    aa.at === ab.at &&
    (aa.steps?.length ?? 0) === (ab.steps?.length ?? 0) &&
    (aa.deliveries?.length ?? 0) === (ab.deliveries?.length ?? 0)
  )
}

/** 引用稳定合并:未变轮保留旧 Turn 引用;在途乐观段不被顶掉。
 *
 * 尾部孤立乐观 user(发送中、assistant 未回)与整段式乐观轮(plan 卡片)
 * 在服务端回显同文本 user 之前保留——否则轮询一拍就把刚发出的气泡
 * 闪掉(双端并发时可复现);回显后由 turnNo 替换与相邻去重吸收。
 */
export function mergeTurns(prev: Turn[], next: Turn[]): Turn[] {
  if (prev.length === 0) return next
  const pSegs = _segments(prev)
  const nSegs = _segments(next)
  const pMap = new Map(pSegs.map((sg) => [sg.turnNo, sg]))
  const out = nSegs.flatMap((ns) => {
    const ps = pMap.get(ns.turnNo)
    return ps && _sameSeg(ps, ns) ? ps.turns : ns.turns
  })
  // 分页前插的更早轮:turnNo 小于服务端窗口最小轮——轮询窗口只含最新,
  // 不保留前缀的话每拍都会把翻页翻出来的旧轮顶掉
  const minNext = nSegs.length ? Math.min(...nSegs.map((s) => s.turnNo)) : Infinity
  const prefix = pSegs
    .filter((ps) => ps.turnNo >= 0 && ps.turnNo < minNext)
    .flatMap((ps) => ps.turns)
  const shownByServer = (t: Turn) => nSegs.some((ns) => ns.turns[0]?.text === t.text)
  const tail: Turn[] = []
  for (const ps of pSegs) {
    if (ps.turnNo >= 0) continue // 窗口内的段由服务端接管,无需兜底
    const head = ps.turns[0]
    if (head?.role === "assistant" && head.text) {
      // 孤立乐观 assistant(chat 完成时轮询已先接管半轮的竞态产物):
      // 服务端已有同文本终态 → 本地份是冗余,吸收不双份
      const dup = nSegs.some(
        (ns) => ns.turns[ns.turns.length - 1]?.text === head.text)
      if (dup) continue
    }
    if (!shownByServer(head)) tail.push(...ps.turns)
  }
  let i = prev.length
  while (i > 0 && prev[i - 1].role === "user") i--
  for (const t of prev.slice(i)) {
    if (!shownByServer(t)) tail.push(t)
  }
  return [...prefix, ...out, ...tail]
}

/** 服务端接管:相邻同文本 user 只留服务端份;plan 卡片重挂。
 *
 * plan 重挂:乐观 plan 轮被服务端文本轮接管后,plan 对象(审批按钮的
 * 载体)注入回显轮的 assistant——方案全文与 plan_text 同源(result 终态),
 * 以文本匹配定位;不重挂则轮询一到审批 UI 就消失(每次 /plan 必现)。
 */
export function adoptServerTurns(prev: Turn[], next: Turn[]): Turn[] {
  const merged = mergeTurns(prev, next)
  const out: Turn[] = []
  for (const t of merged) {
    const last = out[out.length - 1]
    if (t.role === "user" && last?.role === "user" && last.text === t.text) {
      continue // 相邻重复 user:留后(服务端)份
    }
    out.push(t)
  }
  for (const pt of prev) {
    if (!pt.plan) continue
    const idx = out.findIndex(
      (t) => t.role === "assistant" && !t.plan && t.text === pt.plan!.plan_text)
    if (idx >= 0) out[idx] = { ...out[idx], plan: pt.plan }
  }
  return out
}
