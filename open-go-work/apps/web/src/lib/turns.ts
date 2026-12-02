/** 轮次合并(从 ChatPage 抽出可测):乐观 turn 与服务端轮的接管协议。
 *
 * 数据形态三种:服务端轮(带 turnNo,事件流)、本地乐观 turn(无 turnNo:
 * 发送中的 user / plan 卡片)、legacy 转录(无轮号无步骤)。合并原则:
 * 引用稳定(未变轮保留旧引用,memo 边界跳过重绘)+ 在途保护(服务端
 * 未回显前乐观段不被轮询顶掉)+ plan 重挂(卡片对象不因接管消失)。
 */
import type { PlanItem } from "./plansApi"
import type { ChangedFile, TurnBlock, TurnStep, TurnsResponse } from "./sessionsApi"

export interface Turn {
  role: "user" | "assistant"
  text: string
  duration?: number
  at?: string // 发生时刻(ISO):署名行显示;历史带转录 ts,本地发送取本机
  plan?: PlanItem // 方案卡片(/plan):状态随轮询更新
  deliveries?: { channel: string; status: string; delivered_at?: string | null }[] // IM 送达回执(历史注入)
  steps?: TurnStep[] // 中间过程(事件流):折叠条展开(duration 兼轮耗时)
  changedFiles?: ChangedFile[] // P3 轮级 diff 汇总:步骤条上方的「N 个文件改动」行
  turnNo?: number // 轮号(事件流会话):增量合并的对齐键
  executing?: boolean // 执行中轮(此刻正被 CC 跑):渲染执行行
  queued?: boolean // 排队中轮(已收到,等前面的轮跑完才执行):不计时,渲染排队提示
  attachments?: string[] // 轮附件路径(结构化,ADR-009):时间线缩略图数据源
  mergedInto?: number // P1 已并入:这轮提问被并进第 N 轮一起回答(回复挂在 N 轮)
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
    (aa.deliveries?.length ?? 0) === (ab.deliveries?.length ?? 0) &&
    // 排队中 → 执行中:正文一步没变,状态位变了(留着旧引用 = 界面停在「排队中」)
    aa.executing === ab.executing &&
    aa.queued === ab.queued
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
  // 服务端这一拍里已出现的提问,按文本计数(带轮号的才算:乐观份不算)。只看每段
  // 的第一条会漏——连发两条时服务端形态是「A 的提问、B 的提问、一个未完成的
  // assistant」,B 的回显不在段首,乐观份就吸收不掉,时间线里 B 出现两次
  const echoed = new Map<string, number>()
  for (const ns of nSegs) {
    for (const t of ns.turns) {
      if (t.role === "user") echoed.set(t.text, (echoed.get(t.text) ?? 0) + 1)
    }
  }
  const shownByServer = (t: Turn) => (echoed.get(t.text) ?? 0) > 0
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
  const seen = new Map<string, number>()
  for (const t of prev.slice(i)) {
    // 同一句话第 k 次出现:服务端回显了 ≥ k 次才算已被接住(连发两次同一句,
    // 只回显第一条时,第二条的乐观份要留着——否则气泡闪一下又冒出来)
    const k = (seen.get(t.text) ?? 0) + 1
    seen.set(t.text, k)
    if ((echoed.get(t.text) ?? 0) < k) tail.push(t)
  }
  const result = [...prefix, ...out, ...tail]
  // 一个轮都没变就还回原数组:调用方拿它当依赖(useEffect/useMemo),新数组会让
  // 目录轨重算 + 逐条强制布局、自动滚动、整表重渲染每拍都来一遍——有执行中轮时
  // 每 5s 采纳一次,内容常常一字不差(2026-11-30 实测)
  if (result.length === prev.length && result.every((t, k) => t === prev[k])) return prev
  return result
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
  // 同 mergeTurns:一字不差就还回原数组(调用方以引用判「有没有变」)
  if (out.length === prev.length && out.every((t, k) => t === prev[k])) return prev
  return out
}

/** 「加载更早」一页里真正是新的轮:与现有轮同轮号的块不算(没有轮号的乐观份永远算新)。
 *
 *  事件窗口按 seq 硬切,一轮可能横跨两页。在跑的轮在最新页是完整块(服务端把它的
 *  提问取回来了),翻到更早一页时它的前半段又会作为一个块出现——不去重就是同一条
 *  提问两个气泡,还是一对重复的 React key。以最新页为准(它更新、也更完整)。
 *  单独导出:翻页循环靠「这一页 fresh 为空」判断要不要继续往前翻——空页(窗口整段
 *  落在超长轮体内,服务端把残轮整块裁掉)和全是已有轮的页都不是「没有更早的了」。 */
export function freshEarlier(prev: readonly Turn[], older: readonly Turn[]): Turn[] {
  const have = new Set<number>()
  for (const t of prev) if (t.turnNo != null) have.add(t.turnNo)
  return older.filter((t) => t.turnNo == null || !have.has(t.turnNo))
}

/** 「加载更早」取回的旧轮前插 = 新轮在前,原列表原样在后。 */
export function prependEarlier(prev: Turn[], older: Turn[]): Turn[] {
  return [...freshEarlier(prev, older), ...prev]
}

/** 服务端一问一答的块 → 渲染轮(turns 历史)。
 *
 *  每块只有三种状态:**执行中**(此刻正被 CC 跑的那一轮,全列表至多一个)、
 *  **排队中**(已收到,等前面的轮跑完)、**已结束**。同一会话一次只跑一轮、
 *  后到的消息排队(池是 FIFO)——2026-11-30 实案:排队的那条只有提问没有回复,
 *  被当成「执行中」还挂上了计时,真正在跑的那轮(已有阶段性文字)反而没有任何
 *  标记,用户看到的就是「显示在工作,却毫无进展」。
 *  服务端标了 state 就照它;没标(旧服务端)按事件推断:有回复、或留了 error 步骤
 *  (失败/被停止)即已结束,没结束的块里最早的一条才是执行中,其后都是排队中。
 *  更早的空回复是残轮——首跑失败后重试、被中断、轮中并入的重复消息都会留下这种
 *  块——一律不算执行中,也不画空气泡(此前「没有回复 = 执行中」让残轮永远显示一个
 *  假的打字点,2026-11-27 实案:两个「执行中」,其中一个任务结束后也不消失)。
 *  首跑失败后同一条消息重试的残轮整轮不画,否则同一条提问出现两次。
 *  live=false 用于翻页加载的更早消息:页尾那轮没有回复也不是在执行。 */
export function turnsFromBlocks(
  blocks: TurnBlock[],
  { live = true }: { live?: boolean } = {},
): Turn[] {
  const out: Turn[] = []
  const failed = (b: TurnBlock) => b.steps.some((s) => s.kind === "error")
  const settled = (b: TurnBlock) =>
    b.state ? b.state === "done" : !!b.reply || failed(b)
  // 没结束的只可能是末尾连着的一串:后面已经有轮跑完的,再往前的空块只能是残轮
  let lastSettled = -1
  blocks.forEach((b, i) => { if (settled(b)) lastSettled = i })
  const firstOpen = lastSettled + 1
  blocks.forEach((b, i) => {
    const open = live && i > lastSettled
    const running = open && (b.state ? b.state === "running" : i === firstOpen)
    const queued = open && !running
    // 结局文本:有回复用回复;没有回复但留了 error(旧服务端不会把 error 顶上来)
    // 就把错误原文放到回复位——否则被停止/失败的轮只剩一个提问气泡,原因埋在
    // 折叠步骤里,要点开才看得见
    let errText = ""
    for (let j = b.steps.length - 1; j >= 0 && !errText; j--) {
      if (b.steps[j].kind === "error") errText = b.steps[j].text
    }
    const text = b.reply || errText
    // 结局已是 error 的轮:步骤条里不再重复那一行
    const steps = errText ? b.steps.filter((s) => s.kind !== "error") : b.steps
    // 没跑出结果(空回复,或以失败/被停止收场)且下一条是同一句提问 = 重试,残轮整轮不画
    const retried = !open && (!b.reply || failed(b)) &&
      !!b.prompt && blocks[i + 1]?.prompt === b.prompt
    if (b.prompt && !retried) {
      out.push({
        role: "user",
        text: b.prompt,
        turnNo: b.turn_no,
        attachments: b.attachments?.length ? b.attachments : undefined,
      })
    }
    if (b.merged_into != null) {
      // P1 已并入:提问气泡照常,回复区只画「已并入第 N 轮」提示(不复制
      // 回复正文——它挂在吸收轮,复制会双份);可点跳转到第 N 轮
      out.push({
        role: "assistant",
        text: "",
        turnNo: b.turn_no,
        mergedInto: b.merged_into,
        at: b.reply_at ?? undefined,
      })
      return
    }
    if (!open && (retried || !text)) return // 残轮没有正文:不画空气泡,更不画「执行中」
    out.push({
      role: "assistant",
      text,
      at: b.reply_at ?? undefined,
      deliveries: !open && b.deliveries.length ? b.deliveries : undefined,
      steps: steps.length ? steps : undefined,
      changedFiles: b.changed_files?.length ? b.changed_files : undefined,
      duration: b.duration_sec || undefined,
      turnNo: b.turn_no,
      executing: running,
      queued,
    })
  })
  return out
}

/** 最新事件窗口(默认 200 条)是否要放宽到上限重取。
 *
 *  默认窗口整段落在同一个超长轮体内时,窗口里没有该轮的 prompt,服务端把这条
 *  残首轮整轮裁掉 → 返回 0 块。但 has_more 为真说明会话有事件流,不是 legacy
 *  会话——直接当空回退转录视图,时间线就只剩转录里的内容(2026-11-27 实案:
 *  一轮 300+ 事件占满窗口,降级重跑换了 CC 会话号,刷新后整条历史看着没了)。
 *  knownFp 等于当前指纹 = 没有新事件,不必重取(否则空转时每拍都拉大窗口)。 */
export function needsWiderWindow(
  res: Pick<TurnsResponse, "blocks" | "has_more" | "oldest_seq" | "fingerprint">,
  knownFp: number | null,
): boolean {
  return (
    res.blocks.length === 0 &&
    !!res.has_more &&
    res.oldest_seq != null &&
    res.fingerprint !== knownFp
  )
}

/** 发送请求(/api/chat 同步等 CC 整轮)最多直挂多久(毫秒)。
 *
 *  回复本来就有 5s 轮询带回,请求不必一直挂着。实测请求挂到约 10 分钟时,链路上
 *  有环节会把同一个请求原样重发(2026-11-27/28 共四次,间隔 591~599 秒)——一条
 *  消息被执行两遍。到点主动放手:我们自己断开,那个环节就没有机会重发。 */
export const CHAT_POST_MAX_WAIT_MS = 300_000

/** 发送前已有的最大提问轮号(回显判定的基线)。 */
export function maxUserTurnNo(turns: Turn[]): number {
  return turns.reduce(
    (m, t) => (t.role === "user" && t.turnNo != null && t.turnNo > m ? t.turnNo : m), 0)
}

/** 服务端是否已回显「这一次」的提问:轮询带回了带轮号、轮号大于基线(after)的同文
 *  user 轮。——放手的前提:没回显就断开,等于把可能没送达的消息悄悄弄丢。
 *  本地乐观份没有轮号,不算;历史里以前发过的同一句(轮号不大于基线)也不算,否则
 *  重发一句发过的话时会把「没送达」误判成已送达。 */
export function hasServerEcho(turns: Turn[], text: string, after: number): boolean {
  return ownTurnNo(turns, text, after) != null
}

/** 这次发送回显到的轮号:带轮号、轮号大于基线(after)的同文 user 轮。
 *  发送请求收场时,回复要落进与它配对的 assistant——那时列表尾巴上可能已经排着
 *  后来发的轮,不能再默认「最后一条就是本轮」(2026-11-30:回复被追加到排队轮
 *  下面,成了错位的孤儿)。没回显返回 null。 */
export function ownTurnNo(turns: Turn[], text: string, after: number): number | null {
  return turns.find(
    (t) => t.role === "user" && t.turnNo != null && t.turnNo > after && t.text === text,
  )?.turnNo ?? null
}

/** 反代/隧道「等源站等到点」的状态码:Cloudflare 524、nginx 504、408。 */
export const TRANSPORT_TIMEOUT_STATUSES: ReadonlySet<number> = new Set([408, 504, 524])

/** 发送请求没拿到正常响应时的处置:
 *  - handoff:已放手(服务端已回显这一轮,仍在后台跑)——不还原输入、不报错,回复由
 *    轮询带回。三种情形:到点主动断开;反代/隧道到点超时;网络层失败(没拿到响应);
 *  - stopped:用户点了停止(急停掐断了本地请求);
 *  - error:真失败——应用自己报的错,或没回显时的网络失败;还原输入让用户可以重发。 */
export type SendFailure = "handoff" | "stopped" | "error"

export function classifySendFailure(
  e: unknown,
  ctx: { handedOff?: boolean; transportTimeout?: boolean; echoed: boolean },
): SendFailure {
  if (ctx.handedOff || ctx.transportTimeout) return ctx.echoed ? "handoff" : "error"
  if (e instanceof Error && e.name === "AbortError") return "stopped"
  if (e instanceof TypeError && ctx.echoed) return "handoff"
  return "error"
}
