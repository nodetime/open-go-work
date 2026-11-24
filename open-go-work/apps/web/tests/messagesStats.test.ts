/** 消息页统计条用例(概览退役,统计并入消息头)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { statsFrom, type StatsRow } from "../src/features/messages/stats.ts"
import type { StatusResponse } from "../src/lib/api.ts"

const base: StatusResponse = {
  state: "running",
  logged_in: true,
  qrcode_url: null,
  last_error: null,
  last_message_at: null,
  stats: { received: 128, replied: 121, failed: 1 },
  queue_size: 0,
  uptime_sec: 3661,
}

test("四数派生:收到/回复/失败/排队", () => {
  assert.deepEqual(statsFrom(base), { received: 128, replied: 121, failed: 1, queued: 0 })
})

test("status 未到(null)不渲染条:null", () => {
  assert.equal(statsFrom(null), null)
})

test("stats 字段缺失按 0 兜底,不炸渲染", () => {
  const s = { ...base, stats: undefined } as unknown as StatusResponse
  const row = statsFrom(s) as StatsRow
  assert.deepEqual(row, { received: 0, replied: 0, failed: 0, queued: 0 })
})

test("失败>0 标红(warn 位供渲染层取色)", () => {
  const row = statsFrom(base) as StatsRow
  assert.equal(row.failed > 0, true)
})
