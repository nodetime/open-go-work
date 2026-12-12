/** 导航纯源(IA 六定稿 2026-11-25:概览退役;IA 七 2026-11-30:模型并入设置、设置二级页面;
 *  2026-12-07:移动端底栏「自动」换「消息」;IA 八 2026-12-11:租户并入设置二级页,
 *  设置更名「管理与设置」,机器页加入后顶级视图共七个):
 *  视图枚举/NAV/移动端底栏/路径映射与存量兜底,全部纯数据纯函数——
 *  不 import React,tests/navViews.test.ts 直测。
 *  App.tsx 只做接线(路由 effect/保活集合),不在壳里养逻辑。 */
import {
  Building2,
  Clock3,
  Cpu,
  DatabaseBackup,
  Globe,
  IdCard,
  LayoutTemplate,
  MessageSquareText,
  MessagesSquare,
  Package,
  Plug,
  Server,
  Settings,
  Terminal,
  Workflow,
} from "lucide-react"

export type View =
  | "projects"
  | "messages"
  | "im"
  | "packs"
  | "schedules"
  | "sites"
  | "machines"
  | "settings"

export const NAV: { key: View; label: string; icon: typeof Cpu }[] = [
  { key: "projects", label: "项目", icon: Workflow },
  { key: "messages", label: "消息", icon: MessageSquareText },
  { key: "im", label: "IM", icon: MessagesSquare },
  { key: "packs", label: "插件", icon: Package },
  { key: "schedules", label: "自动", icon: Clock3 },
  { key: "sites", label: "站点", icon: Globe },
  { key: "machines", label: "机器", icon: Server },
  { key: "settings", label: "管理与设置", icon: Settings },
]

/** 移动端底部 tab(拇指区,≤4 格):3 个高频直达 + 「更多」收低频。
 *  IA 六定稿:概览退役,统计并入消息头,底栏不再需要概览格。
 *  2026-12-07 用户点名:「自动」换下「消息」上底栏——项目 / 自动 / 插件 + 更多。
 *  与 MORE_VIEWS 互斥、并集为全部视图(tests 守着:换格子不丢视图)。 */
export const TAB_BAR: View[] = ["projects", "schedules", "packs"]
/** 「更多」弹层。IA 七:「模型」撤出——它属于配置不是每天要去的地方,并入设置二级页。
 *  2026-12-07 起收「消息」并排首位:刚从底栏换下,是三者里最高频的。
 *  IA 八:租户撤出——管理域归口「管理与设置」,收进其二级页。 */
export const MORE_VIEWS: View[] = ["messages", "im", "sites", "machines", "settings"]

/** 视图 ↔ 英文路径:URL 首段即视图名,可直书可收藏。 */
export const VIEW_PATHS: Record<View, string> = {
  projects: "/projects",
  messages: "/messages",
  im: "/im",
  packs: "/packs",
  schedules: "/schedules",
  sites: "/sites",
  machines: "/machines",
  settings: "/settings",
}
export const PATH_VIEWS: Record<string, View> = Object.fromEntries(
  (Object.keys(VIEW_PATHS) as View[]).map((v) => [VIEW_PATHS[v].slice(1), v])
)

/** localStorage 上次视图的兜底:老用户无感迁移。
 *  chat(对话退役)/ overview(概览退役)一律落 projects;
 *  models(IA 七并入设置)落 settings;tenants(IA 八并入设置)落 settings;
 *  未存/乱值落 projects——项目工作台是默认首页(IA 2026-11-23 起)。 */
export function savedView(saved: string | null): View {
  if (saved === "chat" || saved === "overview") return "projects"
  if (saved === "models" || saved === "tenants") return "settings"
  return saved && saved in PATH_VIEWS ? (saved as View) : "projects"
}

/** 存量视图值 → 落位网址。比 savedView 多知道两件事:老的 models 直接给模型二级页
 *  (/settings/models)、老的 tenants 给租户二级页(/settings/tenants),老用户打开
 *  根路径还站在原地;其余同 savedView。 */
export function savedViewPath(saved: string | null): string {
  if (saved === "models") return "/settings/models"
  if (saved === "tenants") return "/settings/tenants"
  return VIEW_PATHS[savedView(saved)]
}

/** URL 首段 → 视图;未知/缺省返回 null,由调用方以 savedView 收口。 */
export function viewFromPath(pathname: string): View | null {
  return PATH_VIEWS[pathname.split("/")[1] ?? ""] ?? null
}

// ------------------------------------------------------------------ 设置二级页面(IA 七)

/** 设置的六个分区;顺序即目录顺序(固定,见 SETTINGS_SECTIONS)。
 *  IA 八:租户打头——「管理与设置」的管理域,平台管理员视角。 */
export type SettingsSection =
  | "tenants"
  | "models"
  | "account"
  | "runtime"
  | "templates"
  | "mcp"
  | "storage"

/** 模型分区的两个标签页。键名沿用模型页既有 tab 标识:"models" = 目录。 */
export type ModelsTab = "models" | "usage"

export interface SettingsSectionMeta {
  key: SettingsSection
  /** 目录行与二级页头共用同一个标题 */
  title: string
  /** 一句话说明:目录行与二级页头同一句 */
  blurb: string
  path: string
  icon: typeof Cpu
}

/** 设置首页目录:六行,顺序固定。文案是设计定稿,照抄不改写。 */
export const SETTINGS_SECTIONS: readonly SettingsSectionMeta[] = [
  { key: "tenants", title: "租户", blurb: "租户、成员与套餐,平台管理员视角", path: "/settings/tenants", icon: Building2 },
  { key: "models", title: "模型", blurb: "云端智能体用哪些模型,以及 token 用量", path: "/settings/models", icon: Cpu },
  { key: "account", title: "账号与通道", blurb: "控制台登录、服务端凭证(IM 通道见 IM 页)", path: "/settings/account", icon: IdCard },
  { key: "runtime", title: "运行环境", blurb: "Claude Code 版本、浏览器自动化、构建信息", path: "/settings/runtime", icon: Terminal },
  { key: "templates", title: "项目模板", blurb: "新建项目播种的契约与布局,改完可刷新到已有项目", path: "/settings/templates", icon: LayoutTemplate },
  { key: "mcp", title: "MCP", blurb: "云端智能体 ↔ 平台的能力通道", path: "/settings/mcp", icon: Plug },
  { key: "storage", title: "存储与备份", blurb: "分享存储、技能资产备份", path: "/settings/storage", icon: DatabaseBackup },
]

/** 路径解析结果。section=null 即首页目录;tab 只有模型分区有意义
 *  (其余分区恒为 "models",渲染时不读)。 */
export interface SettingsRoute {
  section: SettingsSection | null
  tab: ModelsTab
}

/** 首页目录的落位;App 在「路径还没解析出来」的过渡帧用它顶上,免得给页面传 null。 */
export const SETTINGS_HUB_ROUTE: SettingsRoute = { section: null, tab: "models" }

/** 保活集合的元素:首页或某个分区——访问过的常驻不卸载。 */
export type SettingsLeaf = SettingsSection | "hub"
export function settingsLeaf(route: SettingsRoute): SettingsLeaf {
  return route.section ?? "hub"
}

/** 模型页标签 ↔ 网址:目录 /settings/models,用量 /settings/models/usage。 */
export function modelsTabPath(tab: ModelsTab): string {
  return tab === "usage" ? "/settings/models/usage" : "/settings/models"
}

/** /settings… → 落位。不认识的路径返回 null,由 App replace 回 /settings。
 *  末尾多一个斜杠容忍(/settings/、/settings/models/)——收藏夹与手输都常见。 */
export function settingsRouteFromPath(pathname: string): SettingsRoute | null {
  if (pathname !== "/settings" && !pathname.startsWith("/settings/")) return null
  const p = pathname.length > 1 && pathname.endsWith("/") ? pathname.slice(0, -1) : pathname
  const rest = p.slice("/settings".length) // "" | "/<分区>" | "/models/usage"
  if (rest === "") return { section: null, tab: "models" }
  const segs = rest.slice(1).split("/")
  const key = segs[0]
  if (segs.length === 1) {
    const hit = SETTINGS_SECTIONS.find((s) => s.key === key)
    return hit ? { section: hit.key, tab: "models" } : null
  }
  // 用量深链只认模型分区下的这一种形态
  if (key === "models" && segs.length === 2 && segs[1] === "usage") {
    return { section: "models", tab: "usage" }
  }
  return null
}

/** 旧深链重定向(收藏夹、别人发过的链接):/models → /settings/models,
 *  /tenants → /settings/tenants(IA 八);其余 null。 */
export function legacyViewRedirect(pathname: string): string | null {
  if (pathname === "/models" || pathname.startsWith("/models/")) return "/settings/models"
  if (pathname === "/tenants" || pathname.startsWith("/tenants/")) return "/settings/tenants"
  return null
}
