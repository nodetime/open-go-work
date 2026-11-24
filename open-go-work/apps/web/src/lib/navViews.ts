/** 导航纯源(IA 六定稿 2026-11-25:概览退役):
 *  视图枚举/NAV/移动端底栏/路径映射与存量兜底,全部纯数据纯函数——
 *  不 import React,tests/navViews.test.ts 直测。
 *  App.tsx 只做接线(路由 effect/保活集合),不在壳里养逻辑。 */
import { Cpu, Globe, MessageSquareText, Package, Settings, Workflow, Clock3 } from "lucide-react"

export type View =
  | "projects"
  | "messages"
  | "packs"
  | "models"
  | "schedules"
  | "sites"
  | "settings"

export const NAV: { key: View; label: string; icon: typeof Cpu }[] = [
  { key: "projects", label: "项目", icon: Workflow },
  { key: "messages", label: "消息", icon: MessageSquareText },
  { key: "packs", label: "插件", icon: Package },
  { key: "models", label: "模型", icon: Cpu },
  { key: "schedules", label: "定时", icon: Clock3 },
  { key: "sites", label: "站点", icon: Globe },
  { key: "settings", label: "设置", icon: Settings },
]

/** 移动端底部 tab(拇指区,≤4 格):3 个高频直达 + 「更多」收低频。
 *  IA 六定稿:概览退役,统计并入消息头,底栏不再需要概览格。 */
export const TAB_BAR: View[] = ["projects", "messages", "packs"]
export const MORE_VIEWS: View[] = ["models", "schedules", "sites", "settings"]

/** 视图 ↔ 英文路径:URL 首段即视图名,可直书可收藏。 */
export const VIEW_PATHS: Record<View, string> = {
  projects: "/projects",
  messages: "/messages",
  packs: "/packs",
  models: "/models",
  schedules: "/schedules",
  sites: "/sites",
  settings: "/settings",
}
export const PATH_VIEWS: Record<string, View> = Object.fromEntries(
  (Object.keys(VIEW_PATHS) as View[]).map((v) => [VIEW_PATHS[v].slice(1), v])
)

/** localStorage 上次视图的兜底:老用户无感迁移。
 *  chat(对话退役)/ overview(概览退役)一律落 projects;
 *  未存/乱值落 projects——项目工作台是默认首页(IA 2026-11-23 起)。 */
export function savedView(saved: string | null): View {
  if (saved === "chat" || saved === "overview") return "projects"
  return saved && saved in PATH_VIEWS ? (saved as View) : "projects"
}

/** URL 首段 → 视图;未知/缺省返回 null,由调用方以 savedView 收口。 */
export function viewFromPath(pathname: string): View | null {
  return PATH_VIEWS[pathname.split("/")[1] ?? ""] ?? null
}
