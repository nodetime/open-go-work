/** 轮次过程叙事(node --test):步骤 -> 叙事项的分组、配对、时长、去重与汇总。 */
import assert from "node:assert/strict"
import { test } from "node:test"

import type { TurnStep } from "../src/lib/sessionsApi.ts"
import {
  buildStory,
  callInput,
  fmtDur,
  storyCounts,
  summaryText,
  type StoryCall,
  type StoryItem,
} from "../src/lib/story.ts"

let seq = 0
const st = (kind: string, extra: Partial<TurnStep> = {}): TurnStep => ({
  seq: ++seq,
  kind,
  tool: "",
  text: "",
  payload: "",
  at: null,
  ...extra,
})
const running = { done: false, answer: "" }
const types = (items: StoryItem[]) => items.map((i) => i.type)
const toolsOf = (item: StoryItem | undefined): Extract<StoryItem, { type: "tools" }> => {
  assert.ok(item?.type === "tools", `应为工具组,实际 ${item?.type}`)
  return item
}
const callsOf = (item: StoryItem | undefined): StoryCall[] =>
  toolsOf(item).rows.flatMap((r) => (r.type === "call" ? [r.call] : []))

test("should_keep_every_narration_in_order_when_running", () => {
  const items = buildStory(
    [st("text", { text: "A" }), st("tool_use", { tool: "Bash" }), st("tool_result"), st("text", { text: "B" })],
    running,
  )
  assert.deepEqual(types(items), ["narration", "tools", "narration"])
  assert.deepEqual(items.flatMap((i) => (i.type === "narration" ? [i.text] : [])), ["A", "B"])
})

test("should_group_tools_with_thinking_inside_when_no_narration_between", () => {
  const items = buildStory(
    [st("tool_use"), st("tool_result"), st("thinking"), st("tool_use"), st("tool_result")],
    running,
  )
  assert.equal(items.length, 1)
  assert.deepEqual(toolsOf(items[0]).rows.map((r) => r.type), ["call", "thinking", "call"])
})

test("should_pair_result_by_ref_when_parallel_calls", () => {
  const ra = st("tool_result", { ref: "A" })
  const rb = st("tool_result", { ref: "B" })
  const items = buildStory([st("tool_use", { ref: "A" }), st("tool_use", { ref: "B" }), rb, ra], running)
  const [first, second] = callsOf(items[0])
  assert.equal(first.result, ra)
  assert.equal(second.result, rb)
})

test("should_pair_result_in_order_when_ref_missing", () => {
  const r1 = st("tool_result")
  const r2 = st("tool_result")
  const items = buildStory([st("tool_use"), st("tool_use"), r1, r2], running)
  const [first, second] = callsOf(items[0])
  assert.equal(first.result, r1)
  assert.equal(second.result, r2)
})

test("should_keep_orphan_result_as_other_row_when_no_call_matches", () => {
  const items = buildStory([st("tool_result", { ref: "gone" })], running)
  assert.equal(items.length, 1)
  assert.deepEqual(toolsOf(items[0]).rows.map((r) => r.type), ["other"])
})

test("should_compute_thinking_seconds_when_iso_times", () => {
  const items = buildStory([st("thinking", { at: "2026-12-09T00:00:24.000+08:00" })], {
    ...running,
    startAt: "2026-12-09T00:00:00.000+08:00",
  })
  assert.ok(items[0]?.type === "thinking")
  assert.equal(items[0].durSec, 24)
})

test("should_return_null_duration_when_at_is_legacy_format", () => {
  const items = buildStory([st("thinking", { at: "12-09 00:00" })], {
    ...running,
    startAt: "2026-12-09T00:00:00.000+08:00",
  })
  assert.ok(items[0]?.type === "thinking")
  assert.equal(items[0].durSec, null)
})

test("should_drop_trailing_narration_included_in_answer_when_done", () => {
  const items = buildStory([st("tool_use"), st("tool_result"), st("text", { text: "最终答" })], {
    done: true,
    answer: "最终答",
  })
  assert.deepEqual(types(items), ["tools"])
})

test("should_only_drop_trailing_narrations_when_done", () => {
  const items = buildStory(
    [st("text", { text: "最终答" }), st("tool_use"), st("tool_result"), st("text", { text: "最终答" })],
    { done: true, answer: "最终答" },
  )
  assert.deepEqual(types(items), ["narration", "tools"])
})

test("should_keep_trailing_narration_when_answer_is_error_text", () => {
  const items = buildStory([st("text", { text: "写到一半" })], { done: true, answer: "已停止" })
  assert.deepEqual(types(items), ["narration"])
})

test("should_keep_narration_when_running", () => {
  const items = buildStory([st("text", { text: "答" })], { done: false, answer: "答" })
  assert.deepEqual(types(items), ["narration"])
})

test("should_close_group_and_emit_error_when_error_step", () => {
  const items = buildStory([st("tool_use"), st("error", { text: "炸了" }), st("tool_use")], running)
  assert.deepEqual(types(items), ["tools", "error", "tools"])
})

test("should_mark_failed_call_when_result_is_error", () => {
  const items = buildStory([st("tool_use", { ref: "t" }), st("tool_result", { ref: "t", is_error: true })], running)
  assert.equal(callsOf(items[0])[0].failed, true)
  assert.equal(toolsOf(items[0]).failed, 1)
})

test("should_count_by_item_class_with_distinct_files", () => {
  const use = (tool: string, item_class: string, payload = "") => st("tool_use", { tool, item_class, payload })
  const items = buildStory(
    [
      use("Bash", "command_execution"),
      use("Bash", "command_execution"),
      use("Edit", "file_change", '{"file_path":"a.py"}'),
      use("Edit", "file_change", '{"file_path":"a.py"}'),
      use("Write", "file_change", '{"file_path":"b.py"}'),
      use("Grep", "search"),
      use("Read", "other"),
    ],
    running,
  )
  assert.deepEqual(storyCounts(items), {
    commands: 2, files: 2, searches: 1, agents: 0, approvals: 0, others: 1,
  })
})

test("should_join_nonzero_counts_when_summarizing", () => {
  const counts = { commands: 2, files: 2, searches: 1, agents: 0, approvals: 0, others: 1 }
  assert.equal(summaryText(counts), "运行 2 条命令 · 改了 2 个文件 · 搜索 1 次 · 使用 1 个工具")
  assert.equal(summaryText({ commands: 0, files: 0, searches: 0, agents: 0, approvals: 0, others: 0 }), "")
})

test("should_format_duration_when_seconds", () => {
  assert.equal(fmtDur(0.4), "<1s")
  assert.equal(fmtDur(7), "7s")
  assert.equal(fmtDur(536), "8m56s")
  assert.equal(fmtDur(59.6), "1m0s") // 进位跨过 60 秒不显示「60s」
})

test("should_read_input_when_payload_is_bare_or_wrapped", () => {
  assert.equal(callInput(st("tool_use", { payload: '{"command":"ls"}' }))?.command, "ls")
  assert.equal(callInput(st("tool_use", { payload: '{"input":{"command":"ls"}}' }))?.command, "ls")
})

test("should_group_large_turn_when_500_steps", () => {
  const steps: TurnStep[] = []
  for (let block = 0; block < 50; block++) {
    steps.push(st("text", { text: `第 ${block} 段` }))
    for (let k = 0; k < 4; k++) {
      const ref = `r-${block}-${k}`
      steps.push(st("tool_use", { ref }), st("tool_result", { ref }))
    }
    steps.push(st("thinking"))
  }
  assert.equal(steps.length, 500)
  const items = buildStory(steps, running)
  assert.equal(items.filter((i) => i.type === "narration").length, 50)
  assert.equal(items.filter((i) => i.type === "tools").length, 50)
  const calls = items.flatMap((i) => (i.type === "tools" ? callsOf(i) : []))
  assert.equal(calls.length, 200)
  assert.ok(calls.every((c) => c.result !== undefined))
})
