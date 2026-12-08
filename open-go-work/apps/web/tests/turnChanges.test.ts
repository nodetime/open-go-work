/** 每轮更改(node --test):合计与部分标记、默认 20 个的折叠切分、diff 行号推导。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import type { DiffHunk } from "../src/lib/sessionsApi.ts"
import { changeTotals, diffRows, splitVisible } from "../src/lib/turnChanges.ts"

const hunk = (old_start: number, new_start: number, lines: string[]): DiffHunk =>
  ({ old_start, old_lines: 0, new_start, new_lines: 0, lines })

test("should_sum_lines_and_flag_partial_when_any_file_partial", () => {
  const totals = changeTotals([
    { path: "a", op: "Edit", added: 2, removed: 1 },
    { path: "b", op: "Write", added: 3, removed: 0, partial: true },
  ])
  assert.deepEqual(totals, { added: 5, removed: 1, partial: true })
})

test("should_show_twenty_and_count_hidden_when_collapsed", () => {
  const { visible, hidden } = splitVisible(Array.from({ length: 25 }, (_, i) => i), false)
  assert.equal(visible.length, 20)
  assert.equal(hidden, 5)
})

test("should_show_all_when_expanded", () => {
  const { visible, hidden } = splitVisible(Array.from({ length: 25 }, (_, i) => i), true)
  assert.equal(visible.length, 25)
  assert.equal(hidden, 0)
})

test("should_number_lines_when_hunk_start_known", () => {
  const rows = diffRows([hunk(3, 3, [" a", "-b", "+c"])])
  assert.deepEqual(rows.map((r) => [r.kind, r.text, r.oldNo, r.newNo]), [
    ["ctx", "a", 3, 3],
    ["del", "b", 4, null],
    ["add", "c", null, 4],
  ])
})

test("should_leave_numbers_null_when_start_unknown", () => {
  const rows = diffRows([hunk(0, 0, ["-b", "+B"])])
  assert.ok(rows.every((r) => r.oldNo === null && r.newNo === null))
})

test("should_insert_gap_between_hunks", () => {
  const rows = diffRows([hunk(1, 1, ["+a"]), hunk(9, 9, ["+b"])])
  assert.deepEqual(rows.map((r) => r.kind), ["add", "gap", "add"])
})
