/** 轮次合并协议(node --test):乐观保护 / 引用稳定 / plan 重挂。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import {
  CHAT_POST_MAX_WAIT_MS,
  TRANSPORT_TIMEOUT_STATUSES,
  adoptServerTurns,
  classifySendFailure,
  freshEarlier,
  hasServerEcho,
  maxUserTurnNo,
  mergeTurns,
  needsWiderWindow,
  ownTurnNo,
  prependEarlier,
  turnsFromBlocks,
  type Turn,
} from "../src/lib/turns.ts"

const u = (text: string, extra: Partial<Turn> = {}): Turn => ({ role: "user", text, ...extra })
const a = (text: string, extra: Partial<Turn> = {}): Turn => ({ role: "assistant", text, ...extra })

test("未变轮保留旧引用(memo 边界跳过重绘)", () => {
  const prev = [u("问"), a("答", { turnNo: 1, at: "T1" })]
  const next = [u("问"), a("答", { turnNo: 1, at: "T1" })]
  const out = mergeTurns(prev, next)
  assert.ok(out[0] === prev[0] && out[1] === prev[1])
})

test("尾部乐观 user 在服务端回显前不被轮询顶掉", () => {
  const prev = [u("问"), a("答", { turnNo: 1, at: "T1" }), u("在途消息")]
  const next = [u("问"), a("答", { turnNo: 1, at: "T1" })]
  const out = mergeTurns(prev, next)
  assert.deepEqual(out.map((t) => t.text), ["问", "答", "在途消息"])
})

test("服务端回显同文本 user 后,乐观份被吸收不双份", () => {
  const prev = [u("问"), a("答", { turnNo: 1, at: "T1" }), u("在途消息")]
  const next = [u("问"), a("答", { turnNo: 1, at: "T1" }), u("在途消息"), a("回", { turnNo: 2, at: "T2" })]
  const out = adoptServerTurns(prev, next)
  assert.deepEqual(out.map((t) => t.text), ["问", "答", "在途消息", "回"])
})

test("plan 卡片重挂:乐观 plan 轮被服务端文本轮接管后审批按钮不消失", () => {
  const plan = { id: 7, status: "pending", plan_text: "方案全文", result: "", session_id: "s" }
  const prev = [u("/plan 重构"), a("", { plan })]
  const next = [u("/plan 重构"), a("方案全文", { turnNo: 1, at: "T1" })]
  const out = adoptServerTurns(prev, next)
  const hit = out.find((t) => t.role === "assistant")
  assert.ok(hit?.plan === plan, "plan 对象应重挂到服务端回显轮")
  assert.equal(hit?.text, "方案全文")
})

test("相邻同文本 user 去重:留服务端份", () => {
  const prev = [u("早")]
  const next = [u("早"), a("好", { turnNo: 1, at: "T1" })]
  const out = adoptServerTurns(prev, next)
  assert.deepEqual(out.map((t) => t.text), ["早", "好"])
})

test("分页前插的旧轮不被后续轮询顶掉", () => {
  // 已加载轮 1(分页前插)+ 轮 5(服务端最新窗口);下一拍轮询只带回轮 5
  const prev = [u("旧问"), a("旧答", { turnNo: 1, at: "T0" }),
                u("问"), a("答", { turnNo: 5, at: "T1" })]
  const next = [u("问"), a("答", { turnNo: 5, at: "T1" })]
  const out = mergeTurns(prev, next)
  assert.deepEqual(out.map((t) => t.text), ["旧问", "旧答", "问", "答"])
})

test("竞态孤儿 assistant 在服务端终态后吸收不双份", () => {
  // chat 完成时轮询已先接回半轮,本地追加的回复成孤儿段(无 user 配对);
  // 服务端终态与之同文本 → 必须吸收,否则时间线出现两条一样的消息
  const prev = [u("问"), a("答", { turnNo: 3, executing: true }), a("答")]
  const next = [u("问"), a("答", { turnNo: 3, at: "T1" })]
  const out = adoptServerTurns(prev, next)
  assert.deepEqual(out.map((t) => t.text), ["问", "答"])
  assert.equal(out.filter((t) => t.text === "答").length, 1)
})

// ---------- 服务端块 → 渲染轮:哪些算「执行中」 ----------
const blk = (turn_no: number, prompt: string, reply: string) => ({
  turn_no,
  prompt,
  reply,
  reply_at: reply ? "2026-11-27T19:09:28+08:00" : null,
  duration_sec: 3,
  steps: [],
  attachments: [],
  deliveries: [],
})
const shape = (t: Turn[]) => t.map((x) => [x.role, x.text, x.executing ?? false])

test("完整的一问一答照常拆成两条", () => {
  assert.deepEqual(shape(turnsFromBlocks([blk(1, "问", "答")])), [
    ["user", "问", false],
    ["assistant", "答", false],
  ])
})

test("最后一轮没有回复才算执行中", () => {
  const t = turnsFromBlocks([blk(1, "问", "答"), blk(2, "再问", "")])
  assert.equal(t.at(-1)?.executing, true)
})

test("更早的空回复是残轮:不算执行中,也不画空气泡", () => {
  const t = turnsFromBlocks([blk(1, "问", ""), blk(2, "再问", "答")])
  assert.equal(t.some((x) => x.executing), false)
  assert.deepEqual(
    t.map((x) => [x.role, x.text]),
    [
      ["user", "问"],
      ["user", "再问"],
      ["assistant", "答"],
    ],
  )
})

test("首跑失败后同一条消息重试:残轮整轮不画,提问只出现一次", () => {
  const t = turnsFromBlocks([blk(3, "只回复两个字", ""), blk(4, "只回复两个字", "收到")])
  assert.deepEqual(
    t.map((x) => [x.role, x.text, x.turnNo]),
    [
      ["user", "只回复两个字", 4],
      ["assistant", "收到", 4],
    ],
  )
})

test("翻页加载的更早消息:页尾那轮没有回复也不算执行中", () => {
  assert.equal(turnsFromBlocks([blk(1, "问", "")], { live: false }).some((x) => x.executing), false)
})

test("没有提问的轮只有一条 assistant", () => {
  assert.deepEqual(
    turnsFromBlocks([blk(1, "", "答")]).map((x) => [x.role, x.text]),
    [["assistant", "答"]],
  )
})

test("轮级 diff 汇总透传:changed_files 非空挂到 assistant 轮,空/缺省不挂", () => {
  const withFiles = {
    ...blk(1, "改文件", "完"),
    steps: [{
      seq: 1, kind: "tool_use", tool: "Edit", text: "/w/a.py",
      payload: "{}", at: "12-03 10:00", item_class: "file_change",
    }],
    changed_files: [{ path: "/w/a.py", op: "Edit" }],
  }
  const asst = turnsFromBlocks([withFiles]).find((x) => x.role === "assistant")
  assert.deepEqual(asst?.changedFiles, [{ path: "/w/a.py", op: "Edit" }])
  // 空列表 / 旧服务端不带回:不挂字段(渲染层按无汇总处理)
  const plain = turnsFromBlocks([blk(2, "纯聊", "答")]).find((x) => x.role === "assistant")
  assert.equal(plain?.changedFiles, undefined)
  const empty = turnsFromBlocks([{ ...blk(3, "空数组", "答"), changed_files: [] }])
    .find((x) => x.role === "assistant")
  assert.equal(empty?.changedFiles, undefined)
})

test("超长轮占满默认窗口(0 块但 has_more):不是 legacy,要放宽重取", () => {
  const cut = { blocks: [], has_more: true, oldest_seq: 27601, fingerprint: 27800 }
  // 首载(无已知指纹)与「超长轮有新事件」(指纹变了)都要重取
  assert.equal(needsWiderWindow(cut, null), true)
  assert.equal(needsWiderWindow({ ...cut, fingerprint: 27801 }, 27800), true)
})

test("指纹未变 / 窗口有块 / 真 legacy(无更早事件):都不重取", () => {
  const fp = 27800
  assert.equal(
    needsWiderWindow({ blocks: [], has_more: true, oldest_seq: 27601, fingerprint: fp }, fp),
    false,
  )
  assert.equal(
    needsWiderWindow(
      { blocks: [blk(1, "问", "答")], has_more: true, oldest_seq: 27601, fingerprint: fp },
      null,
    ),
    false,
  )
  assert.equal(
    needsWiderWindow({ blocks: [], has_more: false, oldest_seq: null, fingerprint: 0 }, null),
    false,
  )
})

test("服务端回显:只认「这一次」新出现的带轮号同文 user 轮(乐观份、历史旧轮都不算)", () => {
  const old = u("继续", { turnNo: 3 }) // 历史里以前发过的同一句
  const optimistic = u("继续") // 本地乐观份
  const echoed = u("继续", { turnNo: 12 }) // 这次服务端回显
  assert.equal(maxUserTurnNo([old, u("别的", { turnNo: 9 }), optimistic]), 9)
  assert.equal(maxUserTurnNo([optimistic]), 0)
  assert.equal(hasServerEcho([old, optimistic], "继续", 9), false)
  assert.equal(hasServerEcho([old, optimistic, echoed], "继续", 9), true)
  assert.equal(hasServerEcho([old, u("别的话", { turnNo: 13 })], "继续", 9), false)
  assert.equal(hasServerEcho([], "继续", 0), false)
})

test("处置分类:到点放手 / 反代隧道超时 / 网络层失败——只要服务端已回显,都算放手", () => {
  const abortErr = Object.assign(new Error("The user aborted a request."), { name: "AbortError" })
  // 到点放手
  assert.equal(classifySendFailure(abortErr, { handedOff: true, echoed: true }), "handoff")
  // 反代/隧道到点超时(Cloudflare 524、nginx 504):服务端已回显 = 这一轮已在它手里
  assert.equal(classifySendFailure(new Error("HTTP 524"), { echoed: true, transportTimeout: true }), "handoff")
  assert.equal(classifySendFailure(new Error("HTTP 524"), { echoed: false, transportTimeout: true }), "error")
  // 网络层失败(没拿到任何响应):已回显 = 已送达,不报错;没回显 = 可能没送达,报错让用户重发
  assert.equal(classifySendFailure(new TypeError("Load failed"), { echoed: true }), "handoff")
  assert.equal(classifySendFailure(new TypeError("Load failed"), { echoed: false }), "error")
})

test("处置分类:应用自己报的错与用户急停,照旧", () => {
  const abortErr = Object.assign(new Error("The user aborted a request."), { name: "AbortError" })
  assert.equal(classifySendFailure(abortErr, { echoed: true }), "stopped")
  assert.equal(classifySendFailure(new Error("HTTP 502"), { echoed: true }), "error") // 应用:claude 执行失败
  assert.equal(classifySendFailure(new Error("HTTP 422"), { echoed: false }), "error")
  assert.deepEqual([...TRANSPORT_TIMEOUT_STATUSES], [408, 504, 524])
})

test("放手时限要远早于链路重发同一个请求的时刻(实测 591~599 秒)", () => {
  assert.ok(CHAT_POST_MAX_WAIT_MS >= 60_000, "太短:短任务也会被放手")
  assert.ok(CHAT_POST_MAX_WAIT_MS <= 540_000, "太晚:还没放手就已被重发")
})

// ---------- 排队中 / 执行中 / 已结束:状态要如实 ----------
// 2026-11-30 实案:同一会话一次只跑一轮,后发的消息排队。排队的那条只有提问、没有回复,
// 被当成了「执行中」并挂计时;真正在跑的那轮(已有阶段性文字)反而没有任何标记——
// 用户看到的就是「显示在工作中,却没有任何进展」。
const err = (text: string) => ({ seq: 1, kind: "error", tool: "", text, payload: "", at: null })
const flag = (t: Turn[]) => t.map((x) => [x.role, x.text, x.executing ?? false, x.queued ?? false])

test("连发两条排队:最早没结束的一轮才是执行中,其后都是排队中", () => {
  assert.deepEqual(flag(turnsFromBlocks([blk(1, "问", "答"), blk(2, "A", ""), blk(3, "B", "")])), [
    ["user", "问", false, false], ["assistant", "答", false, false],
    ["user", "A", false, false], ["assistant", "", true, false],
    ["user", "B", false, false], ["assistant", "", false, true],
  ])
})

test("服务端标了 state 就照它:有阶段性文字的那轮是执行中,后面几条是排队中", () => {
  const t = turnsFromBlocks([
    blk(1, "旧", "答"),
    { ...blk(2, "A", "写到一半的阶段性文字"), state: "running" },
    { ...blk(3, "B", ""), state: "queued" },
    { ...blk(4, "C", ""), state: "queued" },
  ])
  assert.deepEqual(flag(t), [
    ["user", "旧", false, false], ["assistant", "答", false, false],
    ["user", "A", false, false], ["assistant", "写到一半的阶段性文字", true, false],
    ["user", "B", false, false], ["assistant", "", false, true],
    ["user", "C", false, false], ["assistant", "", false, true],
  ])
})

test("服务端标了 done 且没有回复(没下文的空壳):只留提问,不标执行中也不标排队中", () => {
  assert.deepEqual(flag(turnsFromBlocks([{ ...blk(5, "空壳", ""), state: "done" }])), [
    ["user", "空壳", false, false],
  ])
})

test("翻页加载的更早消息:服务端标了 running/queued 也不算在跑", () => {
  const t = turnsFromBlocks(
    [{ ...blk(9, "问", ""), state: "running" }, { ...blk(10, "再问", ""), state: "queued" }],
    { live: false })
  assert.equal(t.some((x) => x.executing || x.queued), false)
})

test("被停止的一轮(留了 error 步骤、没有回复):不算执行中,错误原文显示在回复位", () => {
  // 今天:最后一块没回复 = 执行中 → 停止钮与转圈要等服务端 180 秒死轮甄别才消失
  const e = err("⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,重发任务即可继续")
  const t = turnsFromBlocks([{ ...blk(8, "长任务", ""), steps: [e] }])
  assert.equal(t.some((x) => x.executing || x.queued), false)
  const reply = t.at(-1)
  assert.equal(reply?.role, "assistant")
  assert.equal(reply?.text, e.text)
  assert.deepEqual(reply?.steps ?? [], [], "结局已在回复位,步骤条里不再重复一行")
})

test("出错的残轮后面跟着同文重试:照旧整轮不画,提问只出现一次", () => {
  const t = turnsFromBlocks([
    { ...blk(6, "只回复两个字", ""), steps: [err("⏹ 本轮被中断")] },
    blk(7, "只回复两个字", "收到"),
  ])
  assert.deepEqual(flag(t), [["user", "只回复两个字", false, false], ["assistant", "收到", false, false]])
})

test("连发两条排队:两条乐观提问都被服务端回显吸收,不出现重复气泡", () => {
  const prev = [u("旧", { turnNo: 1 }), a("答", { turnNo: 1, at: "T1" }), u("A"), u("B")]
  // 服务端形态:A 的提问与 B 的提问连着,后面只跟一个未完成的 assistant
  const next = [u("旧", { turnNo: 1 }), a("答", { turnNo: 1, at: "T1" }), u("A", { turnNo: 2 }),
                u("B", { turnNo: 3 }), a("", { turnNo: 3, executing: true })]
  const out = adoptServerTurns(prev, next)
  const users = out.filter((t) => t.role === "user")
  assert.deepEqual(users.map((t) => t.text), ["旧", "A", "B"])
  assert.ok(users.every((t) => t.turnNo != null), "留下的提问都应是服务端份")
})

test("同一句话连发两次,服务端只回显了第一条:第一条乐观份吸收,第二条保留", () => {
  const prev = [u("继续"), u("继续")]
  const next = [u("继续", { turnNo: 5 }), a("", { turnNo: 5, executing: true })]
  const out = adoptServerTurns(prev, next)
  assert.deepEqual(out.map((t) => [t.role, t.text, t.turnNo ?? null]), [
    ["user", "继续", 5], ["assistant", "", 5], ["user", "继续", null],
  ])
})

test("回复落回自己那一轮:按这次回显的提问轮号定位,不被后面的排队轮顶替", () => {
  const turns = [u("旧", { turnNo: 1 }), a("答", { turnNo: 1 }),
                 u("A", { turnNo: 2 }), a("", { turnNo: 2, executing: true }),
                 u("B", { turnNo: 3 }), a("", { turnNo: 3, queued: true })]
  assert.equal(ownTurnNo(turns, "A", 1), 2)
  assert.equal(ownTurnNo(turns, "B", 1), 3)
  assert.equal(ownTurnNo(turns, "没发过", 1), null)
  assert.equal(ownTurnNo(turns, "旧", 1), null, "轮号不大于基线:是历史旧轮,不是这次的回显")
})

test("加载更早:与最新页同轮号的块不前插(横跨两页的轮不再出现第二个提问气泡)", () => {
  // 在跑的长轮(9)在最新页是完整块;更早一页里它的前半段又是一个块——同轮号只留最新页那份
  const latest = [u("长活", { turnNo: 9 }), a("写到一半", { turnNo: 9, executing: true }),
                  u("排队", { turnNo: 10 }), a("", { turnNo: 10, queued: true })]
  const older = [u("旧问", { turnNo: 8 }), a("旧答", { turnNo: 8 }),
                 u("长活", { turnNo: 9 }), a("", { turnNo: 9 }), u("排队", { turnNo: 10 })]
  assert.deepEqual(prependEarlier(latest, older).map((t) => [t.text, t.turnNo]), [
    ["旧问", 8], ["旧答", 8], ["长活", 9], ["写到一半", 9], ["排队", 10], ["", 10],
  ])
  // 没有重复时照常前插,原有对象的引用不变
  const p2 = [u("新", { turnNo: 3 })], o2 = [u("旧", { turnNo: 2 })]
  const out2 = prependEarlier(p2, o2)
  assert.ok(out2[0] === o2[0] && out2[1] === p2[0])
})

test("轮询采纳但一个轮都没变:返回原数组本身(不再触发整表重渲染/目录轨重算/自动滚动)", () => {
  // 2026-11-30 实测:有执行中轮时每 5s 采纳一次,mergeTurns 即使内容没变也返回新数组 →
  // MessageRail 的 items 重算 + readActive() N 次强制布局、useChat 的 scrollIntoView 每拍触发
  const prev = [u("问1", { turnNo: 1 }), a("答1", { turnNo: 1, at: "T1" }),
                u("问2", { turnNo: 2 }), a("跑到一半", { turnNo: 2, at: "T2", executing: true })]
  const same = [u("问1", { turnNo: 1 }), a("答1", { turnNo: 1, at: "T1" }),
                u("问2", { turnNo: 2 }), a("跑到一半", { turnNo: 2, at: "T2", executing: true })]
  assert.ok(mergeTurns(prev, same) === prev, "内容一字不差必须是同一个引用")
  // 内容变了照旧返回新数组(未变轮保留旧引用)
  const changed = [u("问1", { turnNo: 1 }), a("答1", { turnNo: 1, at: "T1" }),
                   u("问2", { turnNo: 2 }), a("写完了", { turnNo: 2, at: "T2", executing: true })]
  const out = mergeTurns(prev, changed)
  assert.ok(out !== prev && out[0] === prev[0] && out[3] !== prev[3] && out[3].text === "写完了")
  // 前插的旧轮 + 没变的新轮:同样是原数组
  const withPrefix = [u("旧问", { turnNo: 0 }), a("旧答", { turnNo: 0 }), ...prev]
  assert.ok(mergeTurns(withPrefix, same) === withPrefix)
})

test("加载更早:freshEarlier 只认这一页里真正新的轮——翻页循环靠它判断「这页有没有带来东西」", () => {
  // 窗口整段落在超长轮体内时服务端回 0 块;或回的块全是最新页已有的轮(横跨两页)。
  // 两种都不是「没有更早的了」:要继续往前翻,而不是 more:false
  const have = [u("长活", { turnNo: 9 }), a("写到一半", { turnNo: 9, executing: true })]
  assert.deepEqual(freshEarlier(have, []), [], "空页:没有新东西")
  assert.deepEqual(freshEarlier(have, [u("长活", { turnNo: 9 }), a("", { turnNo: 9 })]), [],
    "全是已有轮:没有新东西")
  const older = [u("旧问", { turnNo: 8 }), a("旧答", { turnNo: 8 }), u("长活", { turnNo: 9 })]
  const fresh = freshEarlier(have, older)
  assert.deepEqual(fresh.map((t) => t.text), ["旧问", "旧答"])
  // 没有轮号的(乐观份)永远算新;返回的是 older 里的原对象
  const opt = u("发送中")
  assert.ok(freshEarlier(have, [opt])[0] === opt)
  // prependEarlier 就是 [...freshEarlier, ...prev]
  const p = prependEarlier(have, older)
  assert.ok(p.length === 4 && p[0] === older[0] && p[2] === have[0])
})

// ---------------------------------------------------------------- P1 真插队
test("已并入的轮:提问照常,回复位是「已并入第 N 轮」提示(带目标轮号),不转圈不排队", () => {
  const t = turnsFromBlocks([
    blk(1, "问一", "答一"),
    { ...blk(2, "插队的话", ""), state: "done", merged_into: 3 },
    { ...blk(3, "后来的问", "一并答了"), state: "done" },
  ])
  assert.deepEqual(t.map((x) => [x.role, x.turnNo]), [
    ["user", 1], ["assistant", 1],
    ["user", 2], ["assistant", 2],
    ["user", 3], ["assistant", 3],
  ])
  const merged = t[3]
  assert.equal(merged.mergedInto, 3)
  assert.ok(!merged.executing && !merged.queued, "已并入是终局,不转圈不排队")
  assert.equal(merged.text, "", "不复制回复正文(点提示跳到第 3 轮看)")
})

test("merged_into 为空(null/缺字段)的轮照旧按普通轮渲染", () => {
  const t = turnsFromBlocks([{ ...blk(2, "普通轮", "普通答"), state: "done" }])
  assert.equal(t[1].mergedInto, undefined)
  assert.equal(t[1].text, "普通答")
})
