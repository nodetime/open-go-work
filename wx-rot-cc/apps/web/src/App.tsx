import { memo, useCallback, useEffect, useState } from "react"
import { KeyGate } from "@/components/KeyGate"
import { ChatPage } from "@/pages/ChatPage"
import { MessagesPage } from "@/pages/MessagesPage"
import { ModelsPage } from "@/pages/ModelsPage"
import { OverviewPage } from "@/pages/OverviewPage"
import { PacksPage } from "@/pages/PacksPage"
import { ProjectsPage } from "@/pages/ProjectsPage"
import { SchedulesPage } from "@/pages/SchedulesPage"
import { SettingsPage } from "@/pages/SettingsPage"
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
  Bot,
  Cpu,
  Gauge,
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
  | "chat"
  | "projects"
  | "messages"
  | "packs"
  | "models"
  | "schedules"
  | "settings"

const NAV: { key: View; label: string; icon: typeof Gauge }[] = [
  { key: "overview", label: "概览", icon: Gauge },
  { key: "chat", label: "对话", icon: Bot },
  { key: "projects", label: "项目管理", icon: Workflow },
  { key: "messages", label: "消息", icon: MessageSquareText },
  { key: "packs", label: "插件", icon: Package },
  { key: "models", label: "模型", icon: Cpu },
  { key: "schedules", label: "定时", icon: Clock3 },
  { key: "settings", label: "设置", icon: Settings },
]

/** 移动端底部 tab(拇指区,≤5 格规范):4 个高频直达 + 「更多」收低频。 */
const TAB_BAR: View[] = ["chat", "projects", "messages", "packs"]
const MORE_VIEWS: View[] = ["overview", "models", "schedules", "settings"]

/** 重页面 memo:props 引用稳定后,App 轮询/切 tab 不再触发其重渲染。 */
const MOverviewPage = memo(OverviewPage)
const MChatPage = memo(ChatPage)
const MProjectsPage = memo(ProjectsPage)
const MMessagesPage = memo(MessagesPage)
const MPacksPage = memo(PacksPage)
const MModelsPage = memo(ModelsPage)
const MSchedulesPage = memo(SchedulesPage)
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

/** 布局壳:深松侧栏 + 纸面内容区;视图内 state 路由(零路由库依赖)。
 *
 * 默认落在对话(Codex 口子习惯);记住上次访问的视图,localStorage 持久。
 */
const VIEW_KEY = "wxrot.view"

function initialView(): View {
  const saved = localStorage.getItem(VIEW_KEY)
  const keys = ["overview", "chat", "projects", "messages", "packs", "models", "settings"]
  return (saved && keys.includes(saved) ? saved : "chat") as View
}

export default function App() {
  const [view, setView] = useState<View>(initialView)
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [needKey, setNeedKey] = useState(false)
  const [projectId, setProjectId] = useState<number | null>(null)
  // 访问过即保活:切 tab 只切 hidden,不卸载——不重拉数据、图表动画不重放
  const [visited, setVisited] = useState<Set<View>>(() => new Set([initialView()]))
  const [moreOpen, setMoreOpen] = useState(false) // 移动端「更多」弹层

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

  const switchView = useCallback((v: View) => {
    setView(v)
    setMoreOpen(false)
    setVisited((prev) => (prev.has(v) ? prev : new Set(prev).add(v)))
    localStorage.setItem(VIEW_KEY, v)
  }, [])

  const openProject = useCallback((id: number) => {
    setProjectId(id)
    switchView("projects")
  }, [switchView])
  const openMessages = useCallback(() => switchView("messages"), [switchView])

  if (needKey && !getKey()) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-sidebar p-4">
        <div className="w-full max-w-sm rounded-lg border border-white/10 bg-card p-6 shadow-2xl">
          <div className="mb-5 flex items-center gap-2.5">
            <Mark />
            <div>
              <div className="text-sm font-semibold">wx-rot-cc</div>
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
        <span className="text-sm font-semibold">wx-rot-cc</span>
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-sidebar-muted">
          <span
            className="inline-block size-1.5 rounded-full"
            style={{ background: running ? "var(--primary)" : "var(--destructive)" }}
          />
          {status ? (running ? "在线" : "离线") : "连接中"}
        </span>
      </header>

      {/* 桌面侧栏:唯一的重色块 */}
      <aside className="sticky top-0 hidden h-dvh flex-col bg-sidebar px-3 py-5 text-sidebar-foreground lg:flex">
        <div className="mb-8 flex items-center gap-2.5 px-2">
          <Mark dark />
          <div>
            <div className="text-sm font-semibold tracking-wide">wx-rot-cc</div>
            <div className="text-[11px] text-sidebar-muted">数字员工控制台</div>
          </div>
        </div>
        <nav className="space-y-0.5">
          {NAV.map((n) => {
            const Icon = n.icon
            const active = view === n.key
            return (
              <button
                key={n.key}
                onClick={() => switchView(n.key)}
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
                  active
                    ? "bg-sidebar-active font-medium"
                    : "text-sidebar-muted hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
                )}
              >
                <Icon className="size-4" strokeWidth={1.75} />
                {n.label}
              </button>
            )
          })}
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
                selected={projectId}
                onSelect={setProjectId}
                onChanged={load}
              />
            )}
            {n.key === "chat" && <MChatPage projects={projects} />}
            {n.key === "messages" && <MMessagesPage records={records} onChanged={load} />}
            {n.key === "packs" && <MPacksPage projects={projects} onChanged={load} />}
            {n.key === "models" && <MModelsPage onChanged={load} />}
            {n.key === "settings" && <MSettingsPage status={status} onChanged={load} />}
            {n.key === "schedules" && <MSchedulesPage />}
          </div>
        ))}
      </main>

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
