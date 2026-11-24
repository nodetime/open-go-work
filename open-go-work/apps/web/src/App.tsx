import { memo, useCallback, useEffect, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { KeyGate } from "@/components/KeyGate"
import { ProjectTree } from "@/components/ProjectTree"
import { NewProjectDialog } from "@/components/NewProjectCard"
import { MessagesPage } from "@/pages/MessagesPage"
import { ModelsPage } from "@/pages/ModelsPage"
import { OverviewPage } from "@/pages/OverviewPage"
import { PacksPage } from "@/pages/PacksPage"
import { ProjectsPage } from "@/pages/ProjectsPage"
import { SchedulesPage } from "@/pages/SchedulesPage"
import { SettingsPage } from "@/pages/SettingsPage"
import { SitesPage } from "@/pages/SitesPage"
import {
  fetchMessages,
  fetchStatus,
  getKey,
  NeedKeyError,
  type MessageRecord,
  type StatusResponse,
} from "@/lib/api"
import { fetchProjects, type Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import {
  Cpu,
  FolderPlus,
  Gauge,
  Globe,
  MessageSquareText,
  MoreHorizontal,
  Package,
  Settings,
  Workflow,
  X,
  Clock3,
} from "lucide-react"

declare const __BUILD_TIME__: string

type View =
  | "overview"
  | "projects"
  | "messages"
  | "packs"
  | "models"
  | "schedules"
  | "sites"
  | "settings"

const NAV: { key: View; label: string; icon: typeof Gauge }[] = [
  { key: "overview", label: "概览", icon: Gauge },
  { key: "projects", label: "项目", icon: Workflow },
  { key: "messages", label: "消息", icon: MessageSquareText },
  { key: "packs", label: "插件", icon: Package },
  { key: "models", label: "模型", icon: Cpu },
  { key: "schedules", label: "定时", icon: Clock3 },
  { key: "sites", label: "站点", icon: Globe },
  { key: "settings", label: "设置", icon: Settings },
]

/** 移动端底部 tab(拇指区,≤5 格规范):4 个高频直达 + 「更多」收低频。
 *  IA 2026-11-23:「对话」tab 退役,「项目」工作台(会话在内)进首格。 */
const TAB_BAR: View[] = ["projects", "messages", "packs", "overview"]
const MORE_VIEWS: View[] = ["models", "schedules", "sites", "settings"]

/** 重页面 memo:props 引用稳定后,App 轮询/切 tab 不再触发其重渲染。 */
const MOverviewPage = memo(OverviewPage)
const MProjectsPage = memo(ProjectsPage)
const MMessagesPage = memo(MessagesPage)
const MPacksPage = memo(PacksPage)
const MModelsPage = memo(ModelsPage)
const MSchedulesPage = memo(SchedulesPage)
const MSitesPage = memo(SitesPage)
const MSettingsPage = memo(SettingsPage)

/** 内容相同不换引用:5s 轮询的 setState 不再连环触发全树重渲染。
 * status 的 uptime_sec 归一到分钟再比(侧栏显示本来就是分钟粒度)。 */
function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

function sameStatus(a: StatusResponse | null, b: StatusResponse): boolean {
  if (a == null) return false
  const norm = (s: StatusResponse) => ({ ...s, uptime_sec: Math.floor((s.uptime_sec ?? 0) / 60) })
  return sameJson(norm(a), norm(b))
}

/** 布局壳:深松侧栏 + 纸面内容区。视图是 URL 的派生态(react-router),
 *  保活渲染(visited + hidden)照旧——切 tab 不卸载、不重拉数据。
 *
 * / 与未知路径兜底读 localStorage 的上次视图(老用户与 device_matrix 无感);
 * chat 三层路径 /chat/:pid/s/:sid 透传 ChatPage,选中项变化 replace 回写。
 */
const VIEW_KEY = "open-go-work.view"

/** 视图 ↔ 英文路径:URL 首段即视图名,可直书可收藏。 */
const VIEW_PATHS: Record<View, string> = {
  overview: "/overview",
  projects: "/projects",
  messages: "/messages",
  packs: "/packs",
  models: "/models",
  schedules: "/schedules",
  sites: "/sites",
  settings: "/settings",
}
const PATH_VIEWS: Record<string, View> = Object.fromEntries(
  (Object.keys(VIEW_PATHS) as View[]).map((v) => [VIEW_PATHS[v].slice(1), v])
)

/** localStorage 上次视图:/ 兜底的数据源,默认项目工作台(IA 2026-11-23
 *  起「对话」退役;老用户存的 chat 一律映射到 projects)。 */
function savedView(): View {
  const saved = localStorage.getItem(VIEW_KEY)
  if (saved === "chat") return "projects"
  return saved && saved in PATH_VIEWS ? (saved as View) : "projects"
}

/** 视图派生自 URL 首段;/ 与未知路径暂取 savedView,随后 replace 收口。 */
function viewFromPath(pathname: string): View {
  return PATH_VIEWS[pathname.split("/")[1] ?? ""] ?? savedView()
}

/** /projects/:projectId/s/:ccSessionId 解析;会话段用 cc_session_id(UUID,ADR-007
 * 公开标识),不用库内自增行号——行号重建库即漂移且泄露内部计数。 */
/** /d = 项目详情态(IA 二次校正:详情入口在全局左栏,URL 化跨栏同步)。 */
function chatRouteIds(pathname: string): {
  projectId: number | null
  sessionCc: string | null
  detailPid: number | null
} {
  const m = /^\/projects(?:\/(\d+))?(?:\/s\/([A-Za-z0-9-]{8,64})|(\/d))?/.exec(pathname)
  return {
    projectId: m && m[1] ? Number(m[1]) : null,
    sessionCc: (m && m[2]) || null,
    detailPid: m && m[3] && m[1] ? Number(m[1]) : null,
  }
}

/** 旧 /chat/… 深链 → /projects/…(微信推送的历史卡片全是旧链,必须兼容)。 */
function chatLegacyRedirect(pathname: string): string | null {
  if (!pathname.startsWith("/chat")) return null
  return "/projects" + pathname.slice("/chat".length)
}

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  // 视图不再是 state:URL 首段派生,刷新/分享/前进后退天然一致
  const view = viewFromPath(location.pathname)
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [needKey, setNeedKey] = useState(false)
  // 访问过即保活:切 tab 只切 hidden,不卸载——不重拉数据、图表动画不重放
  const [visited, setVisited] = useState<Set<View>>(() => new Set([view]))
  const [moreOpen, setMoreOpen] = useState(false) // 移动端「更多」弹层
  const [newProjOpen, setNewProjOpen] = useState(false) // 新建项目弹卡(一级动作)

  const load = useCallback(() => {
    Promise.all([fetchStatus(), fetchMessages(), fetchProjects()])
      .then(([s, m, p]) => {
        setNeedKey(false)
        setStatus((prev) => (sameStatus(prev, s) ? prev : s))
        setRecords((prev) => (sameJson(prev, m) ? prev : m))
        setProjects((prev) => (sameJson(prev, p) ? prev : p))
      })
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [])

  useEffect(() => {
    load()
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [load])

  // 路由落位:累加保活集合;/ 与未知路径 replace 到上次视图(写透的 open-go-work.view)
  useEffect(() => {
    const legacy = chatLegacyRedirect(location.pathname)
    if (legacy) {
      navigate(legacy, { replace: true })
      return
    }
    setVisited((prev) => (prev.has(view) ? prev : new Set(prev).add(view)))
    const seg = location.pathname.split("/")[1] ?? ""
    if (!(seg in PATH_VIEWS)) navigate(VIEW_PATHS[view], { replace: true })
  }, [view, location.pathname, navigate])

  // tab 切换 = push 导航(浏览器前进/后退可用);visited 照旧在落位 effect 累加
  const switchView = useCallback((v: View) => {
    setMoreOpen(false)
    localStorage.setItem(VIEW_KEY, v) // 写透:/ 兜底与 device_matrix 依赖它
    navigate(VIEW_PATHS[v])
  }, [navigate])

  // chat 选中项回写 URL(replace,不刷历史)。守卫必须闭包最新 pathname:
  // 子组件(ChatPage)的回写 effect 先于本组件任何 effect 执行,切走视图的
  // 那一拍若读到旧路径,会把用户刚 push 的 /projects 拽回 chat
  const syncChatRoute = useCallback(
    (pid: number | null, cc: string | null) => {
      if (!location.pathname.startsWith("/projects")) return
      if (/\/d$/.test(location.pathname)) return // 详情态:选中回写不抹 /d 段
      navigate(
        pid == null ? "/projects" : `/projects/${pid}${cc == null ? "" : `/s/${cc}`}`,
        { replace: true },
      )
    },
    [navigate, location.pathname]
  )
  const chatIds = chatRouteIds(location.pathname)

  const openProject = useCallback((id: number) => {
    navigate(`/projects/${id}`)
  }, [navigate])
  const openMessages = useCallback(() => switchView("messages"), [switchView])

  if (needKey && !getKey()) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-sidebar p-4">
        <div className="w-full max-w-sm rounded-lg border border-white/10 bg-card p-6 shadow-2xl">
          <div className="mb-5 flex items-center gap-2.5">
            <Mark />
            <div>
              <div className="text-sm font-semibold">open-go-work</div>
              <div className="text-xs text-muted-foreground">数字员工控制台</div>
            </div>
          </div>
          <KeyGate onSaved={load} />
        </div>
      </div>
    )
  }

  const running = status?.state === "running"

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[216px_1fr]">
      {/* 移动端顶栏:品牌 + 通道状态,导航全在底部 tab */}
      <header className="sticky top-0 z-20 flex items-center gap-2.5 bg-sidebar px-4 py-2.5 text-sidebar-foreground lg:hidden">
        <Mark dark />
        <span className="text-sm font-semibold">open-go-work</span>
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-sidebar-muted">
          <span
            className="inline-block size-1.5 rounded-full"
            style={{ background: running ? "var(--primary)" : "var(--destructive)" }}
          />
          {status ? (running ? "在线" : "离线") : "连接中"}
        </span>
      </header>

      {/* 桌面侧栏:唯一的重色块 */}
      <aside className="sticky top-0 hidden h-dvh flex-col bg-sidebar px-3 py-5 text-sidebar-foreground lg:flex min-h-0">
        <div className="mb-8 flex items-center gap-2.5 px-2">
          <Mark dark />
          <div>
            <div className="text-sm font-semibold tracking-wide">open-go-work</div>
            <div className="text-[11px] text-sidebar-muted">数字员工控制台</div>
          </div>
        </div>
        {/* IA 五定稿:项目树区域整体常驻左栏,挂在「项目」tab 行正下方
            (用户标注:中栏整块移入;树自足——新聊天/项目→会话/最近/新项目) */}
        <nav className="space-y-0.5">
          {NAV.filter((n) => ["overview", "projects"].includes(n.key)).map((n) => (
            <NavBtn key={n.key} n={n} active={view === n.key} onClick={() => switchView(n.key)} />
          ))}
          {/* 一级动作 tab:新建项目(2026-11-23,用户要求显眼入口;非视图,点击开弹卡不高亮) */}
          <button
            onClick={() => setNewProjOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm text-sidebar-muted transition-colors hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
          >
            <FolderPlus className="size-4" strokeWidth={1.75} />
            新建项目
          </button>
        </nav>
        <ProjectTree projects={projects} activePid={chatIds.projectId} activeCc={chatIds.sessionCc} />
        <nav className="mt-3 space-y-0.5 border-t border-sidebar-active/60 pt-2">
          {NAV.filter((n) => !["overview", "projects"].includes(n.key)).map((n) => (
            <NavBtn key={n.key} n={n} active={view === n.key} onClick={() => switchView(n.key)} />
          ))}
        </nav>
        <div className="mt-auto px-3 py-2 text-[11px] leading-relaxed text-sidebar-muted">
          <span className="mr-1.5 inline-block size-1.5 rounded-full align-middle"
            style={{ background: running ? "var(--primary)" : "var(--destructive)" }} />
          {status ? (running ? "机器人在线" : "机器人离线") : "连接中"}
          {status?.uptime_sec != null && (
            <div className="mt-0.5 tabular-nums">运行 {fmtUptime(status.uptime_sec)}</div>
          )}
        </div>
      </aside>

      <main className="min-w-0 w-full px-4 py-5 pb-[calc(4.75rem+env(safe-area-inset-bottom))] sm:px-6 lg:py-8 lg:pb-8">
        {/* 保活渲染:访问过的视图常驻(仅首访挂载),当前视图 block、其余 hidden */}
        {NAV.filter((n) => visited.has(n.key)).map((n) => (
          <div key={n.key} className={view === n.key ? "block" : "hidden"}>
            {n.key === "overview" && (
              <MOverviewPage
                status={status}
                records={records}
                projects={projects}
                onOpenProject={openProject}
                onOpenMessages={openMessages}
              />
            )}
            {n.key === "projects" && (
              <MProjectsPage
                projects={projects}
                onChanged={load}
                routeProjectId={chatIds.projectId}
                routeSessionCc={chatIds.sessionCc}
                routeDetailPid={chatIds.detailPid}
                syncRoute={syncChatRoute}
              />
            )}
            {n.key === "messages" && <MMessagesPage records={records} onChanged={load} />}
            {n.key === "packs" && <MPacksPage projects={projects} onChanged={load} />}
            {n.key === "models" && <MModelsPage onChanged={load} />}
            {n.key === "settings" && <MSettingsPage status={status} onChanged={load} />}
            {n.key === "schedules" && <MSchedulesPage />}
            {n.key === "sites" && <MSitesPage />}
          </div>
        ))}
      </main>

      {/* 新建项目弹卡(一级动作 tab 与树底入口共用;senders 从项目列表派生) */}
      <NewProjectDialog
        open={newProjOpen}
        onClose={() => setNewProjOpen(false)}
        senders={[...new Set(projects.map((p) => p.sender))]}
      />

      {/* 移动端「更多」弹层:低频视图(概览/模型/设置)从底栏唤起 */}
      {moreOpen && (
        <>
          <div
            className="fixed inset-0 z-30 bg-black/40 lg:hidden"
            onClick={() => setMoreOpen(false)}
          />
          <div className="fixed inset-x-0 bottom-0 z-40 rounded-t-xl border-t border-border bg-card p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))] shadow-2xl lg:hidden">
            <div className="mb-2 flex items-center px-1">
              <span className="text-xs font-medium text-muted-foreground">更多</span>
              <button
                className="ml-auto rounded p-1.5 text-muted-foreground"
                onClick={() => setMoreOpen(false)}
                aria-label="关闭"
              >
                <X className="size-4" />
              </button>
            </div>
            {MORE_VIEWS.map((k) => {
              const n = NAV.find((x) => x.key === k)!
              const Icon = n.icon
              return (
                <button
                  key={k}
                  onClick={() => switchView(k)}
                  className={cn(
                    "flex min-h-12 w-full items-center gap-3 rounded-lg px-3 text-sm transition-colors",
                    view === k ? "text-primary" : "text-foreground/80 active:bg-muted"
                  )}
                >
                  <Icon className="size-4.5" strokeWidth={1.75} />
                  <span className="font-medium">{n.label}</span>
                  {view === k && (
                    <span className="ml-auto text-[11px] text-muted-foreground">当前</span>
                  )}
                </button>
              )
            })}
            <p className="px-3 pt-1 text-[10px] text-muted-foreground/60">
              build {__BUILD_TIME__}
            </p>
          </div>
        </>
      )}

      {/* 移动端底部 tab:4 高频直达 + 更多;拇指区,safe-area 撑底 */}
      <nav className="fixed inset-x-0 bottom-0 z-30 flex border-t border-border bg-card/95 backdrop-blur pb-[env(safe-area-inset-bottom)] lg:hidden">
        {TAB_BAR.map((k) => {
          const n = NAV.find((x) => x.key === k)!
          const Icon = n.icon
          const active = view === k
          return (
            <button
              key={k}
              onClick={() => switchView(k)}
              className={cn(
                "flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5",
                active ? "text-primary" : "text-muted-foreground active:text-foreground"
              )}
            >
              <Icon className="size-5" strokeWidth={active ? 2 : 1.75} />
              <span className="text-[10px] leading-none">{n.label}</span>
            </button>
          )
        })}
        <button
          onClick={() => setMoreOpen((v) => !v)}
          className={cn(
            "flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5",
            moreOpen || MORE_VIEWS.includes(view)
              ? "text-primary"
              : "text-muted-foreground active:text-foreground"
          )}
        >
          <MoreHorizontal className="size-5" strokeWidth={moreOpen ? 2 : 1.75} />
          <span className="text-[10px] leading-none">更多</span>
        </button>
      </nav>
    </div>
  )
}

/** 左栏 tab 行(五定稿:概览/项目在上,树居中,其余在下) */
function NavBtn({
  n,
  active,
  onClick,
}: {
  n: { key: View; label: string; icon: typeof Gauge }
  active: boolean
  onClick: () => void
}) {
  const Icon = n.icon
  return (
    <button
      onClick={onClick}
      className={cn(
        "relative flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
        active
          ? "bg-sidebar-active font-medium text-sidebar-foreground"
          : "text-sidebar-muted hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
      )}
    >
      {active && (
        <span className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-emerald-400/90" />
      )}
      <Icon className="size-4" strokeWidth={1.75} />
      {n.label}
    </button>
  )
}

function Mark({ dark = false }: { dark?: boolean }) {
  return (
    <div
      className={cn(
        "flex size-8 items-center justify-center rounded-md text-sm font-bold",
        dark ? "bg-primary text-primary-foreground" : "bg-primary/10 text-primary"
      )}
    >
      微
    </div>
  )
}

export function fmtUptime(sec: number): string {
  if (sec < 3600) return `${Math.round(sec / 60)} 分钟`
  if (sec < 86400) return `${Math.round(sec / 3600)} 小时`
  return `${Math.round(sec / 86400)} 天`
}
