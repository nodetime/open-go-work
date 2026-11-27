/** 消息目录轨纯逻辑用例:抽样(对标 Orca selectNativeChatRailTicks)、预览文本、条目构建、当前条。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import type { Turn } from "../src/lib/turns.ts"
import {
  buildRailItems,
  findActiveTick,
  railPreviewText,
  sampleTicks,
} from "../src/pages/chat/messageRail.ts"

const user = (text: string, extra: Partial<Turn> = {}): Turn => ({ role: "user", text, ...extra })
const ai = (text: string): Turn => ({ role: "assistant", text })

// ---------- 抽样 ----------
test("消息数不超过上限时全部画出", () => {
  assert.deepEqual(sampleTicks(4), [0, 1, 2, 3])
  assert.deepEqual(sampleTicks(20), Array.from({ length: 20 }, (_, i) => i))
})

test("超过上限时均匀抽样,恰好上限根,首尾必留", () => {
  const t = sampleTicks(27)
  assert.equal(t.length, 20)
  assert.equal(t[0], 0)
  assert.equal(t[19], 26)
  assert.deepEqual(t, [...t].sort((a, b) => a - b))
  assert.equal(new Set(t).size, 20)
})

test("要保留的刻度挤掉离它最近的普通刻度,总数不变", () => {
  const base = sampleTicks(100)
  const interior = base.filter((x) => x > 0 && x < 99)
  const nearest = interior.reduce((a, b) => (Math.abs(b - 50) < Math.abs(a - 50) ? b : a))
  const kept = sampleTicks(100, [50])
  assert.ok(kept.includes(50))
  assert.equal(kept.length, 20)
  assert.ok(!kept.includes(nearest), "离 50 最近的非保留刻度应被挤掉")
  assert.ok(kept.includes(0) && kept.includes(99))
})

test("要保留的刻度已在抽样里时原样返回", () => {
  assert.deepEqual(sampleTicks(100, [0, 99]), base_or_all())
  function base_or_all() {
    return sampleTicks(100)
  }
})

test("上限小于 2 时只给首条,不出 NaN", () => {
  assert.deepEqual(sampleTicks(5, [], 1), [0])
})

test("没有消息时没有刻度", () => {
  assert.deepEqual(sampleTicks(0), [])
})

// ---------- 预览文本 ----------
test("预览文本压掉换行和连续空白", () => {
  assert.equal(railPreviewText("第一行\n\n  第二行\t\t第三行  "), "第一行 第二行 第三行")
})

test("预览文本超过 200 字截断", () => {
  assert.equal(railPreviewText("字".repeat(260)).length, 200)
})

test("截断不切开代理对(表情不被劈成半个)", () => {
  assert.equal(railPreviewText("a".repeat(199) + "😀" + "b"), "a".repeat(199))
})

test("空文本与纯空白得到空串", () => {
  assert.equal(railPreviewText(""), "")
  assert.equal(railPreviewText(" \n\t "), "")
})

// ---------- 条目构建 ----------
test("只收人类消息,序号是它在 turns 里的位置", () => {
  const items = buildRailItems([user("一"), ai("回一"), user("二"), ai("回二"), user("三")])
  assert.deepEqual(
    items.map((i) => i.idx),
    [0, 2, 4],
  )
})

test("回复预览取紧随其后的那条 AI 消息", () => {
  assert.equal(buildRailItems([user("问"), ai("答")])[0].reply, "答")
})

test("后面还没有 AI 回复时回复预览为空串", () => {
  assert.equal(buildRailItems([user("问")])[0].reply, "")
  assert.equal(buildRailItems([ai("旧答"), user("新问")])[0].reply, "")
})

test("只有附件的消息文本为空并标记有附件", () => {
  const [it] = buildRailItems([user("", { attachments: ["a.png"] })])
  assert.equal(it.text, "")
  assert.equal(it.hasAttachments, true)
})

test("条目保留原消息对象的引用(向上加载更早消息后序号整体后移,引用不变)", () => {
  const first = user("一")
  const [item] = buildRailItems([first, ai("回")])
  assert.equal(item.turn, first)
})

// ---------- 当前条 ----------
const box = (scrollTop: number, clientHeight: number, scrollHeight: number) => ({
  scrollTop,
  clientHeight,
  scrollHeight,
})

test("没有消息时没有当前条", () => {
  assert.equal(findActiveTick([], box(0, 600, 1000)), null)
})

test("滚到底时当前条是最后一条", () => {
  assert.equal(findActiveTick([-900, -300, 500], box(900, 600, 1500)), 2)
})

test("当前条是顶边已到视口上沿的最后一条", () => {
  // 顶边偏移:-700 已滚过,-200 已滚过,300 还在下面
  assert.equal(findActiveTick([-700, -200, 300, 1200], box(700, 600, 2400)), 1)
})

test("全部消息都还在下面时取第一条", () => {
  assert.equal(findActiveTick([80, 400, 900], box(0, 600, 1500)), 0)
})
