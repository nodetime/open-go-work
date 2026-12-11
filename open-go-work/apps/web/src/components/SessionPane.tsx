/** 侧栏内容栏(IA 九:取代旧 ProjectTree):搜索 + 新建菜单 + 机器筛选 + 「待你处理」提醒
 *  + 机器 > 项目 > 会话三层树。一级入口在左侧窄图标轨(SideRail),这里只管会话导航。
 *  会话状态点:运行中(琥珀脉动)/ 待审批(琥珀空心环)/ 空闲(灰点);
 *  运行数向上汇总到项目行、机器行与机器筛选芯片,折叠后也看得见哪里在干活。
 *  点击经 URL 导航(路由是唯一真源,与主区 useChat 天然同步);折叠态落 localStorage。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import {
  ChevronDown,
  FolderCog,
  FolderPlus,
  MessageSquarePlus,
  Plus,
  Search,
  Trash2,
} from "lucide-react"
import { deleteSession, fetchSessions, type ChatSession } from "@/lib/sessionsApi"
import { deleteProject, type Project } from "@/lib/projectsApi"
import { fetchMachines } from "@/lib/machinesApi"
import type { Machine } from "@/lib/machines"
import {
  activityTotals,
  buildTree,
  firstWaiting,
  type Activity,
  type SessionState,
  type TreeMachine,
} from "@/lib/sidebarModel"
import { onHubChange } from "@/hooks/useHubSocket"
import { cn } from "@/lib/utils"

const COLLAPSED_KEY = "open-go-work.sidebar.collapsed"
const MACHINES_POLL_MS = 30_000
const CLOCK_TICK_MS = 60_000

function readCollapsed(): Record<string, boolean> {
  try {
    const v = JSON.parse(localStorage.getItem(COLLAPSED_KEY) ?? "{}")
    return v && typeof v === "object" ? (v as Record<string, boolean>) : {}
  } catch {
    return {}
  }
}

/** 会话状态点:运行中脉动、待审批空心环、空闲淡点;当前会话的空闲点用主色。 */
export function StateDot({ state, current }: { state: SessionState; current?: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "size-1.5 shrink-0 rounded-full",
        state === "running" && "bg-accent motion-safe:animate-pulse",
        state === "waiting" && "border-2 border-accent bg-transparent",
        state === "idle" && (current ? "bg-primary" : "bg-sidebar-muted/40"),
      )}
    />
  )
}

function MachineDot({ online }: { online: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "size-1.5 shrink-0 rounded-full",
        online ? "bg-grow" : "border border-sidebar-muted bg-transparent",
      )}
    />
  )
}

function activityBadge(running: number, waiting: number): string {
  const parts = []
  if (running > 0) parts.push(`${running} 运行中`)
  if (waiting > 0) parts.push(`${waiting} 待审批`)
  return parts.join(" · ")
}

export function SessionPane({
  projects,
  activePid,
  activeCc,
  activity,
  onChanged,
  onNewProject,
}: {
  projects: Project[]
  activePid: number | null
  activeCc: string | null
  /** 会话活动(App 持有唯一一份,图标轨角标同源) */
  activity: Activity
  /** 删除项目后刷新 App 的项目列表 */
  onChanged?: () => void
  onNewProject: () => void
}) {
  const navigate = useNavigate()
  const [sessions, setSessions] = useState<Record<number, ChatSession[]>>({})
  const [machines, setMachines] = useState<Machine[]>([])
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>(readCollapsed)
  const [query, setQuery] = useState("")
  const [machineFilter, setMachineFilter] = useState("all")
  const [menuOpen, setMenuOpen] = useState(false)
  const [now, setNow] = useState(() => new Date())
  const menuRef = useRef<HTMLDivElement | null>(null)

  const load = useCallback((pid: number) => {
    fetchSessions(pid)
      .then((list) => setSessions((prev) => ({ ...prev, [pid]: list })))
      .catch(() => setSessions((prev) => ({ ...prev, [pid]: [] })))
  }, [])

  // 新会话落地回执:useChat 建完广播,刷对应项目让新行立即可见
  useEffect(() => {
    const onCreated = (ev: Event) => {
      const pid = (ev as CustomEvent<{ pid: number }>).detail?.pid
      if (pid != null) load(pid)
    }
    window.addEventListener("ogw:session-created", onCreated)
    return () => window.removeEventListener("ogw:session-created", onCreated)
  }, [load])

  // 项目集合变化:补拉还没有会话列表的项目
  useEffect(() => {
    projects.forEach((p) => {
      if (sessions[p.id] == null) load(p.id)
    })
  }, [projects, sessions, load])

  // 一轮跑完(会话从「运行中」退出):该项目的标题与更新时间可能变了,补拉一次
  const prevRunning = useRef<string[]>([])
  useEffect(() => {
    const finished = prevRunning.current.filter((cc) => !activity.running.includes(cc))
    prevRunning.current = activity.running
    if (finished.length === 0) return
    for (const [pid, list] of Object.entries(sessions)) {
      if (list.some((s) => s.cc_session_id != null && finished.includes(s.cc_session_id))) load(Number(pid))
    }
  }, [activity.running, sessions, load])

  // 机器列表(在线态与内存):枢纽通知即拉,30s 兜底
  useEffect(() => {
    let alive = true
    const pull = () => {
      if (document.hidden) return
      fetchMachines()
        .then((list) => alive && setMachines(list))
        .catch(() => {})
    }
    pull()
    const timer = window.setInterval(pull, MACHINES_POLL_MS)
    const off = onHubChange(pull)
    return () => {
      alive = false
      window.clearInterval(timer)
      off()
    }
  }, [])

  // 相对时间每分钟刷一次
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), CLOCK_TICK_MS)
    return () => window.clearInterval(timer)
  }, [])

  // 新建菜单:点外面收起
  useEffect(() => {
    if (!menuOpen) return
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false)
    }
    document.addEventListener("mousedown", onDown)
    return () => document.removeEventListener("mousedown", onDown)
  }, [menuOpen])

  const toggle = (key: string) =>
    setCollapsed((prev) => {
      const next = { ...prev, [key]: !prev[key] }
      try {
        localStorage.setItem(COLLAPSED_KEY, JSON.stringify(next))
      } catch {
        /* 无痕模式写不进:折叠态只在本次生效 */
      }
      return next
    })

  const tree = useMemo(
    () => buildTree({ projects, sessions, activity, machines, query, machineFilter, now }),
    [projects, sessions, activity, machines, query, machineFilter, now],
  )
  // 筛选芯片的运行数要看全量,不受当前筛选与搜索影响
  const fullTree = useMemo(
    () => buildTree({ projects, sessions, activity, machines, query: "", machineFilter: "all", now }),
    [projects, sessions, activity, machines, now],
  )
  const waiting = firstWaiting(fullTree)
  const waitingTotal = activityTotals(fullTree).waiting
  const searching = query.trim() !== ""
  const newPid = activePid ?? projects[0]?.id ?? null

  const pick = (pid: number, s: { cc: string | null; id: number }) =>
    navigate(`/projects/${pid}/s/${s.cc ?? s.id}`)

  const removeSession = async (pid: number, s: { id: number; title: string; cc: string | null }) => {
    if (!window.confirm(`删除会话「${s.title || "未命名"}」?消息、轮事件与 CC 转录将一并清除,不可恢复。`)) return
    try {
      await deleteSession(s.id)
    } catch (e) {
      window.alert(`删除失败:${e instanceof Error ? e.message : "未知错误"}`)
      return
    }
    const rest = await fetchSessions(pid).catch(() => [] as ChatSession[])
    setSessions((prev) => ({ ...prev, [pid]: rest }))
    if (activeCc != null && s.cc === activeCc) {
      const next = rest[0]
      navigate(next?.cc_session_id ? `/projects/${pid}/s/${next.cc_session_id}` : `/projects/${pid}`)
    }
  }

  /** 删除项目:二次确认列明后果——库内会话/消息级联,本地工作区进回收站,远端机器目录连根删除 */
  const removeProject = async (pid: number) => {
    const p = projects.find((x) => x.id === pid)
    if (!p) return
    const remote = p.node_id != null
    const detail = remote
      ? "将删除:该项目的全部会话与消息记录、技能包授权;\n并连根删除远端机器上的工作目录及其全部内容(含 git 仓库,不可恢复)。\n需要机器在线。"
      : "将删除:该项目的全部会话与消息记录、技能包授权;\n本地工作区目录移入回收站(data/trash,可找回)。"
    if (!window.confirm(`删除项目「${p.name}」?\n\n${detail}\n\n此操作不可撤销。`)) return
    try {
      await deleteProject(p.id)
    } catch (e) {
      window.alert(`删除失败:${e instanceof Error ? e.message : "未知错误"}`)
      return
    }
    navigate("/projects")
    onChanged?.()
  }

  const newChat = (pid: number | null) => {
    if (pid != null) window.dispatchEvent(new CustomEvent("ogw:new-session", { detail: { pid } }))
  }

  const chips = fullTree.length > 1 || machines.length > 1
  const chipList: { id: string; name: string; online: boolean; busy: boolean }[] = [
    ...fullTree.map((m) => ({ id: m.id, name: m.name, online: m.online, busy: m.running + m.waiting > 0 })),
  ]

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* 搜索 + 新建 */}
      <div className="flex gap-1.5 px-2.5 pb-1.5 pt-1">
        <label className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-sidebar-muted" strokeWidth={1.75} />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setQuery("")}
            placeholder="搜索项目或会话"
            aria-label="搜索项目或会话"
            className="h-8 w-full rounded-lg border border-white/10 bg-black/20 pl-8 pr-2 text-[12.5px] text-sidebar-foreground outline-none placeholder:text-sidebar-muted focus:border-grow/50"
          />
        </label>
        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setMenuOpen((v) => !v)}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            className="flex h-8 items-center gap-1 rounded-lg bg-primary px-2.5 text-[12.5px] font-semibold text-primary-foreground transition-opacity hover:opacity-90"
          >
            <Plus className="size-3.5" strokeWidth={2.2} />
            新建
          </button>
          {menuOpen && (
            <div role="menu" className="absolute right-0 top-9 z-30 w-44 rounded-lg border border-white/10 bg-[#12200d] p-1 shadow-xl">
              <button
                role="menuitem"
                type="button"
                disabled={newPid == null}
                onClick={() => {
                  setMenuOpen(false)
                  newChat(newPid)
                }}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[12.5px] text-sidebar-foreground transition-colors hover:bg-sidebar-active disabled:opacity-40"
              >
                <MessageSquarePlus className="size-3.5" strokeWidth={1.75} />
                新建聊天
              </button>
              <button
                role="menuitem"
                type="button"
                onClick={() => {
                  setMenuOpen(false)
                  onNewProject()
                }}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[12.5px] text-sidebar-foreground transition-colors hover:bg-sidebar-active"
              >
                <FolderPlus className="size-3.5" strokeWidth={1.75} />
                新建项目(含 Git 导入)
              </button>
            </div>
          )}
        </div>
      </div>

      {/* 机器筛选:只有一台机器时不占位 */}
      {chips && (
        <div role="group" aria-label="按机器筛选" className="flex gap-1.5 overflow-x-auto px-2.5 pb-2 [scrollbar-width:none]">
          {[{ id: "all", name: "全部", online: true, busy: false }, ...chipList].map((c) => (
            <button
              key={c.id}
              type="button"
              aria-pressed={machineFilter === c.id}
              onClick={() => setMachineFilter(c.id)}
              className={cn(
                "flex h-6 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-[11.5px] transition-colors",
                machineFilter === c.id
                  ? "border-grow/40 bg-sidebar-active text-sidebar-foreground"
                  : "border-white/10 text-sidebar-muted hover:text-sidebar-foreground",
              )}
            >
              {c.id !== "all" && <MachineDot online={c.online} />}
              {c.name}
              {c.busy && <span aria-label="有会话在运行" className="size-1.5 rounded-full bg-accent motion-safe:animate-pulse" />}
            </button>
          ))}
        </div>
      )}

      {/* 待你处理:有会话在等审批才出现,取代旧「最近」 */}
      {waiting && (
        <button
          type="button"
          onClick={() => navigate(`/projects/${waiting.projectId}/s/${waiting.cc ?? waiting.sessionId}`)}
          className="mx-2.5 mb-2 block rounded-lg border border-accent/35 bg-accent/10 px-2.5 py-1.5 text-left text-[12px] text-sidebar-foreground"
        >
          <span className="block text-[10.5px] tracking-wide text-accent">待你处理 · {waitingTotal}</span>
          <span className="block truncate">
            {waiting.title || "未命名"} <span className="text-sidebar-muted">· {waiting.projectName}</span>
          </span>
        </button>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-2 pr-1">
        {tree.map((m) => (
          <MachineGroup
            key={m.id}
            m={m}
            open={searching || !collapsed[`m:${m.id}`]}
            onToggle={() => toggle(`m:${m.id}`)}
          >
            {m.projects.map((p) => {
              const open = searching || !collapsed[`p:${p.id}`]
              return (
                <div key={p.id} className={cn(!m.online && "opacity-60")}>
                  <div className="group/proj flex items-center">
                    <button
                      type="button"
                      onClick={() => toggle(`p:${p.id}`)}
                      aria-label={open ? "收拢项目" : "展开项目"}
                      className="rounded p-0.5 text-sidebar-muted/60 transition-colors hover:bg-sidebar-active hover:text-sidebar-foreground"
                    >
                      <ChevronDown className={cn("size-3 transition-transform duration-200", !open && "-rotate-90")} />
                    </button>
                    <button
                      type="button"
                      onClick={() => navigate(`/projects/${p.id}`)}
                      className={cn(
                        "ml-0.5 flex min-w-0 flex-1 items-center gap-1.5 rounded px-1.5 py-1.5 text-left text-[13px] transition-colors",
                        activePid === p.id ? "font-medium text-sidebar-foreground" : "text-sidebar-foreground/85 hover:text-sidebar-foreground",
                      )}
                    >
                      <span className="truncate">{p.name}</span>
                      {p.running + p.waiting > 0 ? (
                        <span className="ml-auto shrink-0 rounded-full bg-accent/15 px-1.5 text-[10px] font-medium tabular-nums text-accent">
                          {p.running + p.waiting} 进行
                        </span>
                      ) : (
                        <span className="ml-auto shrink-0 text-[10px] tabular-nums text-sidebar-muted/60">{p.sessions.length}</span>
                      )}
                    </button>
                    <span className="hidden shrink-0 items-center group-hover/proj:flex">
                      {m.online && (
                        <button
                          type="button"
                          title="在此项目新建聊天"
                          aria-label={`在 ${p.name} 新建聊天`}
                          onClick={() => {
                            navigate(`/projects/${p.id}`)
                            newChat(p.id)
                          }}
                          className="rounded p-1 text-sidebar-muted/70 transition-colors hover:bg-sidebar-active hover:text-grow"
                        >
                          <Plus className="size-3.5" strokeWidth={1.75} />
                        </button>
                      )}
                      <button
                        type="button"
                        title="项目详情(技能包/站点/流水)"
                        aria-label={`${p.name} 项目详情`}
                        onClick={() => navigate(`/projects/${p.id}/d`)}
                        className="rounded p-1 text-sidebar-muted/70 transition-colors hover:bg-sidebar-active hover:text-sidebar-foreground"
                      >
                        <FolderCog className="size-3.5" strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        title="删除项目"
                        aria-label={`删除项目 ${p.name}`}
                        onClick={() => void removeProject(p.id)}
                        className="rounded p-1 text-sidebar-muted/70 transition-colors hover:bg-sidebar-active hover:text-destructive"
                      >
                        <Trash2 className="size-3.5" strokeWidth={1.75} />
                      </button>
                    </span>
                  </div>
                  {open && (
                    <div className="mb-1 ml-3.5 space-y-0.5 border-l border-white/10 pl-1.5">
                      {p.sessions.map((s) => {
                        const active = activePid === p.id && activeCc != null && s.cc === activeCc
                        return (
                          <div
                            key={s.id}
                            className={cn(
                              "group/ses flex items-center rounded-md transition-colors",
                              active ? "bg-sidebar-active shadow-[inset_2px_0_0_var(--grow)]" : "hover:bg-sidebar-active/50",
                            )}
                          >
                            <button
                              type="button"
                              onClick={() => pick(p.id, s)}
                              aria-current={active ? "page" : undefined}
                              className={cn(
                                "flex min-w-0 flex-1 items-center gap-2 py-1.5 pl-2 pr-1 text-left text-[12.5px] transition-colors",
                                active ? "font-medium text-sidebar-foreground" : "text-sidebar-muted hover:text-sidebar-foreground",
                              )}
                            >
                              <StateDot state={s.state} current={active} />
                              <span className="min-w-0 flex-1 truncate">{s.title || "未命名"}</span>
                              <span
                                className={cn(
                                  "shrink-0 text-[10.5px] tabular-nums group-hover/ses:hidden",
                                  s.state === "idle" ? "text-sidebar-muted/60" : "font-medium text-accent",
                                )}
                              >
                                {s.hint}
                              </span>
                            </button>
                            <button
                              type="button"
                              title="删除会话"
                              aria-label={`删除会话 ${s.title || "未命名"}`}
                              onClick={() => void removeSession(p.id, s)}
                              className="mr-1 hidden shrink-0 rounded p-1 text-sidebar-muted/60 transition-colors hover:bg-destructive/25 hover:text-red-300 group-hover/ses:block"
                            >
                              <Trash2 className="size-3.5" strokeWidth={1.75} />
                            </button>
                          </div>
                        )
                      })}
                      {p.sessions.length === 0 && (
                        <p className="py-1 pl-2 text-[11px] text-sidebar-muted/50">无会话</p>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </MachineGroup>
        ))}
        {tree.length === 0 && (
          <p className="px-2 py-6 text-center text-[11.5px] text-sidebar-muted/70">
            {searching ? `没有匹配「${query.trim()}」的项目或会话` : "还没有项目"}
          </p>
        )}
      </div>
    </div>
  )
}

function MachineGroup({
  m,
  open,
  onToggle,
  children,
}: {
  m: TreeMachine
  open: boolean
  onToggle: () => void
  children: React.ReactNode
}) {
  const busy = activityBadge(m.running, m.waiting)
  return (
    <section className="mb-1">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 px-1.5 py-1.5 text-left text-[11px] text-sidebar-muted transition-colors hover:text-sidebar-foreground"
      >
        <ChevronDown className={cn("size-3 shrink-0 transition-transform duration-200", !open && "-rotate-90")} />
        <MachineDot online={m.online} />
        <span className="truncate font-semibold tracking-wide">{m.name}</span>
        <span className="ml-auto flex shrink-0 items-center gap-1.5 tabular-nums">
          {busy ? (
            <span className="font-medium text-accent">{busy}</span>
          ) : !m.online ? (
            <span>离线</span>
          ) : m.memoryPercent != null ? (
            <span title={`内存已用 ${m.memoryPercent}%`} className="flex items-center gap-1">
              <span className="inline-block h-1 w-6 overflow-hidden rounded-full bg-white/15">
                <span
                  className={cn("block h-full", m.memoryPercent >= 85 ? "bg-accent" : "bg-grow")}
                  style={{ width: `${Math.min(m.memoryPercent, 100)}%` }}
                />
              </span>
              {m.memoryPercent}%
            </span>
          ) : null}
        </span>
      </button>
      {open && <div>{children}</div>}
    </section>
  )
}
