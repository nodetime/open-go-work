/** 轮次合并协议(node --test):乐观保护 / 引用稳定 / plan 重挂。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import {
  CHAT_POST_MAX_WAIT_MS,
  TRANSPORT_TIMEOUT_STATUSES,
  adoptServerTurns,
  classifySendFailure,
  hasServerEcho,
  maxUserTurnNo,
  mergeTurns,
  needsWiderWindow,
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
