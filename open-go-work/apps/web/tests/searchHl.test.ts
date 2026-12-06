/** searchHl(2026-12-06 文件搜索高亮)测试:node --test,实测数字驱动。 */
import test from "node:test"
import assert from "node:assert/strict"
import { hlSegments } from "../src/lib/searchHl.ts"

test("空查询整段不命中", () => {
  assert.deepEqual(hlSegments("abc", ""), [{ t: "abc", hit: false }])
  assert.deepEqual(hlSegments("abc", "  "), [{ t: "abc", hit: false }])
})

test("单次命中切三段", () => {
  assert.deepEqual(hlSegments("src/app.py", "app"), [
    { t: "src/", hit: false },
    { t: "app", hit: true },
    { t: ".py", hit: false },
  ])
})

test("大小写不敏感(与后端匹配规则一致)", () => {
  assert.deepEqual(hlSegments("TODO fix", "todo"), [
    { t: "TODO", hit: true },
    { t: " fix", hit: false },
  ])
})

test("多次命中各成一段", () => {
  assert.deepEqual(hlSegments("aXbXc", "x"), [
    { t: "a", hit: false },
    { t: "X", hit: true },
    { t: "b", hit: false },
    { t: "X", hit: true },
    { t: "c", hit: false },
  ])
})

test("整串命中与无命中", () => {
  assert.deepEqual(hlSegments("app", "app"), [{ t: "app", hit: true }])
  assert.deepEqual(hlSegments("README", "zzz"), [{ t: "README", hit: false }])
})

test("相邻命中不合并(逐次报告)", () => {
  assert.deepEqual(hlSegments("aaa", "a"), [
    { t: "a", hit: true },
    { t: "a", hit: true },
    { t: "a", hit: true },
  ])
})

test("中文与首尾命中", () => {
  assert.deepEqual(hlSegments("中文行包含 needle", "包含"), [
    { t: "中文行", hit: false },
    { t: "包含", hit: true },
    { t: " needle", hit: false },
  ])
  assert.deepEqual(hlSegments("hit.txt", "hit"), [
    { t: "hit", hit: true },
    { t: ".txt", hit: false },
  ])
})
