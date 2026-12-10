/** VirtualTurns 用例:虚拟化启用阈值之外的纯逻辑——稳定键(跨会话不撞
 *  缓存/前插保持)、首测高度启发式(边界 clamp)。渲染面(absolute 行、
 *  measureElement)依赖真实布局,不在 jsdom 里测,走无头实弹。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { VIRTUALIZE_MIN, estimateTurnSize, turnItemKey } from "../src/pages/chat/turnVirtual.ts"

const u = (text: string, turnNo?: number) => ({ role: "user", text, turnNo }) as const

test("稳定键:带会话前缀,跨会话同轮号不撞测量缓存", () => {
  assert.equal(turnItemKey(u("hi", 3), 0, "d1"), "d1:u3")
  assert.equal(turnItemKey(u("hi", 3), 0, "d2"), "d2:u3")
  // assistant 轮同款 role 首字母区分
  assert.equal(turnItemKey({ role: "assistant", text: "ok", turnNo: 3 } as never, 0, "d1"), "d1:a3")
})

test("稳定键:turnNo 缺失(进行中临时块)退 index 键", () => {
  assert.equal(turnItemKey(u("..."), 7, "d1"), "d1:i7")
  assert.notEqual(turnItemKey(u("..."), 7, "d1"), turnItemKey(u("..."), 8, "d1"))
})

test("首测高度:短文本下限 88,长文本上限 1600,线性段单调", () => {
  assert.equal(estimateTurnSize(u("")), 88)
  assert.equal(estimateTurnSize(u("x".repeat(10))), Math.round(88 + 10 * 0.35))
  const a = estimateTurnSize(u("x".repeat(500)))
  const b = estimateTurnSize(u("x".repeat(1000)))
  assert.ok(a < b && b <= 1600)
  assert.equal(estimateTurnSize(u("x".repeat(9000))), 1600)
})

test("阈值:VIRTUALIZE_MIN 为正整数(短会话全渲染的边界)", () => {
  assert.ok(Number.isInteger(VIRTUALIZE_MIN) && VIRTUALIZE_MIN > 0)
})
