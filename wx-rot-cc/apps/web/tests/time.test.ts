/** formatFriendlyTime 用例:今天/昨天/周内/今年/往年 五档(设计已批口径)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { formatFriendlyTime } from "../src/lib/time.ts"

const at = (y: number, mo: number, d: number, h: number, mi: number) =>
  new Date(y, mo - 1, d, h, mi).toISOString()

test("今天只显示时刻", () => {
  const now = new Date(2026, 8, 24, 20, 0) // 2026-09-24 20:00(本地时区)
  assert.equal(formatFriendlyTime(at(2026, 9, 24, 14, 32), now), "14:32")
})

test("昨天带昨天前缀", () => {
  const now = new Date(2026, 8, 24, 20, 0)
  assert.equal(formatFriendlyTime(at(2026, 9, 23, 9, 5), now), "昨天 09:05")
})

test("昨天深夜距现在不足24h仍算昨天(日历日语义)", () => {
  const now = new Date(2026, 8, 24, 20, 0)
  assert.equal(formatFriendlyTime(at(2026, 9, 23, 23, 0), now), "昨天 23:00")
})

test("7天内显示星期", () => {
  const now = new Date(2026, 8, 24, 20, 0) // 周四
  assert.equal(formatFriendlyTime(at(2026, 9, 21, 11, 30), now), "周一 11:30")
})

test("今年更早显示月日", () => {
  const now = new Date(2026, 8, 24, 20, 0)
  assert.equal(formatFriendlyTime(at(2026, 3, 2, 8, 1), now), "3月2日 08:01")
})

test("往年才带年份", () => {
  const now = new Date(2026, 8, 24, 20, 0)
  assert.equal(formatFriendlyTime(at(2025, 12, 31, 23, 59), now), "2025年12月31日 23:59")
})

test("未来时间(时钟偏差)按今天兜底", () => {
  const now = new Date(2026, 8, 24, 20, 0)
  assert.equal(formatFriendlyTime(at(2026, 9, 24, 20, 30), now), "20:30")
})
