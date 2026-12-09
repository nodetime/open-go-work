/** 每轮更改(node --test):合计与部分标记、默认 20 个的折叠切分、diff 行号推导、
 *  绝对路径→项目相对换算(右键侧栏大 diff 的桥)。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import type { DiffHunk } from "../src/lib/sessionsApi.ts"
import { changeTotals, diffRows, relToProject, splitVisible } from "../src/lib/turnChanges.ts"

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

const CWD = "/srv/work/p1"
const REL_CWD = "data/work/p1" // /api/projects 实际返回形态(相对服务端根)
const ABS = "/srv/open-go-work/apps/server/data/work/p1"

test("should_strip_project_prefix_for_inside_paths", () => {
  assert.equal(relToProject(`${CWD}/deliver/a.md`, CWD), "deliver/a.md")
  assert.equal(relToProject(`${CWD}/x`, `${CWD}/`), "x") // cwd 尾斜杠容错
  // 相对 cwd:按「/cwd/」完整段在绝对路径中定位(实测 API 形态)
  assert.equal(relToProject(`${ABS}/tmp/a.mjs`, REL_CWD), "tmp/a.mjs")
})

test("should_return_null_outside_project_or_degenerate", () => {
  assert.equal(relToProject("/home/admin/.claude/projects/x/mem.md", CWD), null) // 项目外(记忆文件)
  assert.equal(relToProject("/srv/open-go-work/apps/web/src/a.tsx", REL_CWD), null) // 相对 cwd:大仓别处
  assert.equal(relToProject(CWD, CWD), null) // 目录本身,不是文件
  assert.equal(relToProject(`${CWD}x/y`, CWD), null) // 前缀相似但不同名目录
  assert.equal(relToProject(`/x${REL_CWD}/a`, REL_CWD), null) // 相对段要完整(/xdata 不算)
  assert.equal(relToProject(`${CWD}/a.md`, null), null) // 无 cwd
})
