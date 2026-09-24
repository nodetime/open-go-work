import { useCallback, useEffect, useState } from "react"
import { KeyGate } from "@/components/KeyGate"
import { ChatPage } from "@/pages/ChatPage"
import { MessagesPage } from "@/pages/MessagesPage"
import { ModelsPage } from "@/pages/ModelsPage"
import { OverviewPage } from "@/pages/OverviewPage"
import { PacksPage } from "@/pages/PacksPage"
import { ProjectsPage } from "@/pages/ProjectsPage"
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
  Package,
  Settings,
  Workflow,
} from "lucide-react"

type View =
  | "overview"
  | "chat"
  | "projects"
  | "messages"
  | "packs"
  | "models"
  | "settings"

const NAV: { key: View; label: string; icon: typeof Gauge }[] = [
  { key: "overview", label: "概览", icon: Gauge },
  { key: "chat", label: "对话", icon: Bot },
  { key: "projects", label: "项目", icon: Workflow },
  { key: "messages", label: "消息", icon: MessageSquareText },
  { key: "packs", label: "技能包", icon: Package },
  { key: "models", label: "模型", icon: Cpu },
  { key: "settings", label: "设置", icon: Settings },
]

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

  const load = useCallback(() => {
    Promise.all([fetchStatus(), fetchMessages(), fetchProjects()])
      .then(([s, m, p]) => {
        setStatus(s)
        setRecords(m)
        setProjects(p)
        setNeedKey(false)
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
    localStorage.setItem(VIEW_KEY, v)
  }, [])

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
      {/* 移动端顶栏 */}
      <header className="sticky top-0 z-20 flex items-center gap-3 bg-sidebar px-4 py-2.5 text-sidebar-foreground lg:hidden">
        <Mark dark />
        <span className="text-sm font-semibold">wx-rot-cc</span>
        <nav className="scrollbar-none ml-auto flex gap-1 overflow-x-auto">
          {NAV.map((n) => (
            <button
              key={n.key}
              onClick={() => switchView(n.key)}
              className={cn(
                "rounded px-2.5 py-1 text-xs whitespace-nowrap",
                view === n.key
                  ? "bg-sidebar-active text-sidebar-foreground"
                  : "text-sidebar-muted"
              )}
            >
              {n.label}
            </button>
          ))}
        </nav>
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

      <main className="w-full px-4 py-6 pb-20 sm:px-6 lg:py-8">
        {view === "overview" && (
          <OverviewPage
            status={status}
            records={records}
            projects={projects}
            onOpenProject={(id) => {
              setProjectId(id)
              setView("projects")
            }}
            onOpenMessages={() => setView("messages")}
          />
        )}
        {view === "projects" && (
          <ProjectsPage
            projects={projects}
            selected={projectId}
            onSelect={setProjectId}
            onChanged={load}
          />
        )}
        {view === "chat" && <ChatPage projects={projects} />}
        {view === "messages" && <MessagesPage records={records} onChanged={load} />}
        {view === "packs" && <PacksPage projects={projects} onChanged={load} />}
        {view === "models" && <ModelsPage onChanged={load} />}
        {view === "settings" && <SettingsPage status={status} onChanged={load} />}
      </main>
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
