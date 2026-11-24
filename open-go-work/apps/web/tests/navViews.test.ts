/** IA 六定稿(2026-11-25)用例:概览退役后的导航纯函数。
 *  跑法:npm test(node --test,零依赖,不进 vite/tsc 链)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  NAV,
  TAB_BAR,
  MORE_VIEWS,
  VIEW_PATHS,
  viewFromPath,
  savedView,
} from "../src/lib/navViews.ts"

test("概览退役:NAV 不再有 overview 项", () => {
  assert.equal(NAV.some((n) => n.key === "overview"), false)
  // 上组:项目/消息(消息顶替概览位置);总数 8→7
  assert.equal(NAV.length, 7)
  assert.equal(NAV[0].key, "projects")
  assert.equal(NAV[1].key, "messages")
})

test("移动端底栏 3 格 + 更多:概览撤出 TAB_BAR", () => {
  assert.deepEqual(TAB_BAR, ["projects", "messages", "packs"])
  assert.equal(TAB_BAR.includes("overview"), false)
  // 低频四件套照旧进「更多」
  assert.deepEqual(MORE_VIEWS, ["models", "schedules", "sites", "settings"])
})

test("路由表删 /overview:URL 兜底为 null(由 savedView 收口)", () => {
  assert.equal("overview" in VIEW_PATHS, false)
  assert.equal(viewFromPath("/overview"), null)
  assert.equal(viewFromPath("/messages"), "messages")
  assert.equal(viewFromPath("/projects"), "projects")
  assert.equal(viewFromPath("/"), null)
  assert.equal(viewFromPath("/nope"), null)
})

test("savedView:存量 overview 一律落 projects(老用户无感)", () => {
  assert.equal(savedView("overview"), "projects")
  assert.equal(savedView("chat"), "projects") // 历史映射保持
  assert.equal(savedView(null), "projects")
  assert.equal(savedView("messages"), "messages")
  assert.equal(savedView("garbage"), "projects")
})
