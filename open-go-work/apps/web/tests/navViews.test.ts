/** IA 六定稿(2026-11-25)用例:概览退役后的导航纯函数;
 *  IA 七(2026-11-30):模型并入设置、设置二级页面网址。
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
  savedViewPath,
  SETTINGS_SECTIONS,
  SETTINGS_HUB_ROUTE,
  settingsRouteFromPath,
  settingsLeaf,
  modelsTabPath,
  legacyViewRedirect,
} from "../src/lib/navViews.ts"

test("IA 八:租户并入设置、机器页加入后 NAV 总数 8(2026-12-12 加 IM),设置更名「管理与设置」", () => {
  assert.equal(NAV.some((n) => n.key === "models"), false)
  assert.equal(NAV.some((n) => n.key === "overview"), false)
  assert.equal(NAV.some((n) => n.key === "tenants"), false)
  assert.equal(NAV.length, 8)
  assert.equal(NAV[0].key, "projects")
  assert.equal(NAV[1].key, "messages")
  // 消息之后紧跟 IM(渠道与会话/群的归口),再是:插件 / 定时 / 站点 / 机器 / 设置
  assert.deepEqual(
    NAV.slice(2).map((n) => n.key),
    ["im", "packs", "schedules", "sites", "machines", "settings"],
  )
  assert.equal(NAV.find((n) => n.key === "settings")!.label, "管理与设置")
})

test("移动端底栏 3 格 + 更多(2026-12-07 用户点名):项目/自动/插件,消息收进「更多」居首", () => {
  assert.deepEqual(TAB_BAR, ["projects", "schedules", "packs"])
  assert.equal(TAB_BAR.includes("overview"), false)
  assert.deepEqual(MORE_VIEWS, ["messages", "im", "sites", "machines", "settings"])
})

test("底栏与「更多」互斥、并集恰为全部视图:换格子时没有视图会丢、也没有重复", () => {
  const all = [...TAB_BAR, ...MORE_VIEWS]
  assert.equal(new Set(all).size, all.length, "同一视图不该既在底栏又在「更多」")
  assert.deepEqual([...all].sort(), NAV.map((n) => n.key).sort())
})

test("路由表:/overview 与 /models 都不再是视图(URL 兜底为 null,由 savedView 收口)", () => {
  assert.equal("overview" in VIEW_PATHS, false)
  assert.equal("models" in VIEW_PATHS, false)
  assert.equal(viewFromPath("/overview"), null)
  assert.equal(viewFromPath("/models"), null)
  assert.equal(viewFromPath("/tenants"), null)
  assert.equal(viewFromPath("/settings/tenants"), "settings")
  assert.equal(viewFromPath("/messages"), "messages")
  assert.equal(viewFromPath("/projects"), "projects")
  assert.equal(viewFromPath("/settings"), "settings")
  // 设置二级页面首段仍是 settings:左栏「设置」在 /settings/… 下都高亮
  assert.equal(viewFromPath("/settings/models"), "settings")
  assert.equal(viewFromPath("/settings/models/usage"), "settings")
  assert.equal(viewFromPath("/"), null)
  assert.equal(viewFromPath("/nope"), null)
})

test("savedView:存量 overview/chat 落 projects;存量 models/tenants 落 settings(老用户无感)", () => {
  assert.equal(savedView("overview"), "projects")
  assert.equal(savedView("chat"), "projects") // 历史映射保持
  assert.equal(savedView("models"), "settings")
  assert.equal(savedView("tenants"), "settings")
  assert.equal(savedView(null), "projects")
  assert.equal(savedView("messages"), "messages")
  assert.equal(savedView("garbage"), "projects")
})

test("savedViewPath:存量 models/tenants 直接落各自二级页;其余同 savedView 的网址", () => {
  assert.equal(savedViewPath("models"), "/settings/models")
  assert.equal(savedViewPath("tenants"), "/settings/tenants")
  assert.equal(savedViewPath("settings"), "/settings")
  assert.equal(savedViewPath("messages"), "/messages")
  assert.equal(savedViewPath("projects"), "/projects")
  assert.equal(savedViewPath("chat"), "/projects")
  assert.equal(savedViewPath("overview"), "/projects")
  assert.equal(savedViewPath(null), "/projects")
  assert.equal(savedViewPath("garbage"), "/projects")
})

test("SETTINGS_SECTIONS:七行顺序固定(租户打头)、网址与分区一一对应、每行有图标", () => {
  assert.deepEqual(
    SETTINGS_SECTIONS.map((s) => s.key),
    ["tenants", "models", "account", "runtime", "templates", "mcp", "storage"],
  )
  assert.deepEqual(
    SETTINGS_SECTIONS.map((s) => s.path),
    [
      "/settings/tenants",
      "/settings/models",
      "/settings/account",
      "/settings/runtime",
      "/settings/templates",
      "/settings/mcp",
      "/settings/storage",
    ],
  )
  assert.deepEqual(
    SETTINGS_SECTIONS.map((s) => s.title),
    ["租户", "模型", "账号与通道", "运行环境", "项目模板", "MCP", "存储与备份"],
  )
  for (const s of SETTINGS_SECTIONS) {
    // lucide 图标是 forwardRef 对象(不是函数):认 React 的 forward_ref 标记才算「有图标」
    assert.equal(typeof s.icon, "object", `${s.key} 缺图标`)
    assert.equal(
      (s.icon as { $$typeof?: symbol }).$$typeof,
      Symbol.for("react.forward_ref"),
      `${s.key} 的图标不是 React 组件`,
    )
    assert.ok(s.blurb.length > 0, `${s.key} 缺说明`)
  }
})

test("settingsRouteFromPath:/settings(含末尾斜杠)是首页目录", () => {
  assert.deepEqual(settingsRouteFromPath("/settings"), SETTINGS_HUB_ROUTE)
  assert.deepEqual(settingsRouteFromPath("/settings/"), SETTINGS_HUB_ROUTE)
  assert.deepEqual(SETTINGS_HUB_ROUTE, { section: null, tab: "models" })
})

test("settingsRouteFromPath:五个分区各自落位,标签缺省为目录", () => {
  for (const s of SETTINGS_SECTIONS) {
    assert.deepEqual(settingsRouteFromPath(s.path), { section: s.key, tab: "models" })
  }
})

test("settingsRouteFromPath:用量深链落在用量标签;目录标签网址不带 usage", () => {
  assert.deepEqual(settingsRouteFromPath("/settings/models/usage"), {
    section: "models",
    tab: "usage",
  })
  assert.deepEqual(settingsRouteFromPath("/settings/models"), {
    section: "models",
    tab: "models",
  })
  // usage 只属于模型分区:别的分区下没有这个子路径
  assert.equal(settingsRouteFromPath("/settings/account/usage"), null)
})

test("settingsRouteFromPath:末尾多一个斜杠容忍(收藏夹/手输常见)", () => {
  assert.deepEqual(settingsRouteFromPath("/settings/models/"), {
    section: "models",
    tab: "models",
  })
  assert.deepEqual(settingsRouteFromPath("/settings/models/usage/"), {
    section: "models",
    tab: "usage",
  })
  assert.deepEqual(settingsRouteFromPath("/settings/account/"), {
    section: "account",
    tab: "models",
  })
})

test("settingsRouteFromPath:不认识的路径给 null(App 据此 replace 回 /settings)", () => {
  assert.equal(settingsRouteFromPath("/settings/nope"), null)
  assert.equal(settingsRouteFromPath("/settings/models/nope"), null)
  assert.equal(settingsRouteFromPath("/settings/models/usage/extra"), null)
  assert.equal(settingsRouteFromPath("/settings//"), null)
  assert.equal(settingsRouteFromPath("/settings/Models"), null) // 大小写不凑合
  assert.equal(settingsRouteFromPath("/settingsmodels"), null)
  assert.equal(settingsRouteFromPath("/projects"), null)
  assert.equal(settingsRouteFromPath("/models"), null)
  assert.equal(settingsRouteFromPath("/"), null)
})

test("settingsLeaf:首页与各分区对应保活集合的元素", () => {
  assert.equal(settingsLeaf(SETTINGS_HUB_ROUTE), "hub")
  assert.equal(settingsLeaf({ section: "models", tab: "usage" }), "models")
  assert.equal(settingsLeaf({ section: "storage", tab: "models" }), "storage")
})

test("modelsTabPath:目录/用量两个标签各自的网址(与 settingsRouteFromPath 互逆)", () => {
  assert.equal(modelsTabPath("models"), "/settings/models")
  assert.equal(modelsTabPath("usage"), "/settings/models/usage")
  for (const tab of ["models", "usage"] as const) {
    assert.equal(settingsRouteFromPath(modelsTabPath(tab))?.tab, tab)
  }
})

test("legacyViewRedirect:旧 /models 及其子路径一律到 /settings/models,其余 null", () => {
  assert.equal(legacyViewRedirect("/models"), "/settings/models")
  assert.equal(legacyViewRedirect("/tenants"), "/settings/tenants")
  assert.equal(legacyViewRedirect("/tenants/x"), "/settings/tenants")
  assert.equal(legacyViewRedirect("/models/"), "/settings/models")
  assert.equal(legacyViewRedirect("/models/usage"), "/settings/models")
  assert.equal(legacyViewRedirect("/settings"), null)
  assert.equal(legacyViewRedirect("/settings/models"), null)
  assert.equal(legacyViewRedirect("/projects"), null)
  assert.equal(legacyViewRedirect("/modelsfoo"), null) // 前缀像但不是 /models
  assert.equal(legacyViewRedirect("/"), null)
})
