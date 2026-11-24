/** 轮次合并协议(node --test):乐观保护 / 引用稳定 / plan 重挂。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import { adoptServerTurns, mergeTurns, type Turn } from "../src/lib/turns.ts"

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
