/** 机器标签纯函数:输入校验、收集、筛选、切换、行内折叠。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  MAX_USER_TAGS,
  collectTags,
  filterByTags,
  parseTagInput,
  toggleTag,
  visibleTags,
} from "../src/lib/machineTags.ts"
import type { Machine } from "../src/lib/machines.ts"

function machine(id: string, tags: string[], system: string[] = []): Machine {
  return {
    id, kind: "remote", name: `m${id}`, online: true, state: "running", latest_verdict: "ready",
    model_source: "gateway", open_workd_version: "0.1.0", os: "linux", arch: "x64",
    last_heartbeat_at: null, project_count: 0, availability: "available", reason: "",
    tags, system_tags: system,
  }
}

// --- parseTagInput ---

test("should_trim_and_lowercase_a_valid_tag", () => {
  assert.deepEqual(parseTagInput("  GPU ", [], []), { ok: true, tag: "gpu" })
  assert.deepEqual(parseTagInput("build-box.2", [], []), { ok: true, tag: "build-box.2" })
})

test("should_reject_empty_cjk_and_malformed_input_with_a_message", () => {
  for (const raw of ["", "   ", "中文", "has space", "-lead", ".lead", "a/b", "x".repeat(33)]) {
    const result = parseTagInput(raw, [], [])
    assert.equal(result.ok, false, raw)
    if (!result.ok) assert.ok(result.error.length > 0)
  }
})

test("should_accept_a_tag_of_exactly_32_chars", () => {
  assert.equal(parseTagInput("a".repeat(32), [], []).ok, true)
})

test("should_reject_a_duplicate_of_an_existing_user_tag_case_insensitively", () => {
  const result = parseTagInput("GPU", ["gpu"], [])
  assert.equal(result.ok, false)
  if (!result.ok) assert.match(result.error, /已有/)
})

test("should_reject_a_tag_the_system_already_provides", () => {
  const result = parseTagInput("docker", [], ["docker", "os-linux"])
  assert.equal(result.ok, false)
  if (!result.ok) assert.match(result.error, /系统/)
})

test("should_reject_when_the_machine_already_has_the_maximum_number_of_tags", () => {
  const existing = Array.from({ length: MAX_USER_TAGS }, (_, n) => `t${n}`)
  const result = parseTagInput("one-more", existing, [])
  assert.equal(result.ok, false)
  if (!result.ok) assert.match(result.error, new RegExp(String(MAX_USER_TAGS)))
})

// --- collectTags ---

test("should_collect_unique_tags_with_machine_counts_user_tags_first", () => {
  const options = collectTags([
    machine("1", ["lab", "gpu"], ["os-linux", "docker"]),
    machine("2", ["lab"], ["os-linux"]),
    machine("3", [], ["os-darwin"]),
  ])
  assert.deepEqual(options, [
    { tag: "lab", system: false, count: 2 },
    { tag: "gpu", system: false, count: 1 },
    { tag: "os-linux", system: true, count: 2 },
    { tag: "docker", system: true, count: 1 },
    { tag: "os-darwin", system: true, count: 1 },
  ])
})

test("should_treat_a_tag_that_is_both_user_and_system_on_different_machines_as_user", () => {
  // 同名只会出现在不同机器上(同一台机器后端拒绝),列表里按用户标签展示
  const options = collectTags([machine("1", ["docker"]), machine("2", [], ["docker"])])
  assert.deepEqual(options, [{ tag: "docker", system: false, count: 2 }])
})

test("should_tolerate_machines_without_tag_fields", () => {
  const bare = { ...machine("1", []), tags: undefined, system_tags: undefined } as unknown as Machine
  assert.deepEqual(collectTags([bare]), [])
  assert.equal(filterByTags([bare], ["x"]).length, 0)
  assert.equal(filterByTags([bare], []).length, 1)
})

// --- filterByTags / toggleTag ---

test("should_keep_machines_that_have_all_selected_tags_across_user_and_system", () => {
  const list = [machine("1", ["lab"], ["arch-arm64"]), machine("2", ["lab", "gpu"], ["arch-x64"]), machine("3", [], [])]
  const ids = (selected: string[]) => filterByTags(list, selected).map((m) => m.id)
  assert.deepEqual(ids([]), ["1", "2", "3"])
  assert.deepEqual(ids(["lab"]), ["1", "2"])
  assert.deepEqual(ids(["lab", "gpu"]), ["2"])
  assert.deepEqual(ids(["arch-arm64"]), ["1"])
  assert.deepEqual(ids(["lab", "arch-arm64", "gpu"]), [])
})

test("should_toggle_a_tag_in_and_out_of_the_selection_without_mutating", () => {
  const start: readonly string[] = ["a"]
  assert.deepEqual(toggleTag(start, "b"), ["a", "b"])
  assert.deepEqual(toggleTag(start, "a"), [])
  assert.deepEqual(start, ["a"])
})

// --- visibleTags ---

test("should_fold_tags_beyond_the_limit_into_a_count", () => {
  assert.deepEqual(visibleTags(["a", "b"], 3), { shown: ["a", "b"], hidden: 0 })
  assert.deepEqual(visibleTags(["a", "b", "c", "d", "e"], 3), { shown: ["a", "b", "c"], hidden: 2 })
  assert.deepEqual(visibleTags([], 3), { shown: [], hidden: 0 })
})
