/** 项目树(全局左栏主体,IA 2026-11-23 二次校正:Codex 形态一栏到底)。
 *  左栏 = ＋新聊天 → 项目分组(内嵌会话,缩进)→ 最近;
 *  点击经 URL 导航(路由是唯一真源,与主区 useChat 天然同步)。
 *  会话列表懒拉:项目展开时 fetchSessions;选中态由 routeProps 派生。
 *  IA 六定稿:新建项目收一级 tab(树底入口删);整树可被「项目」tab 行收起。 */
import { useCallback, useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import { ChevronDown, FolderCog, Plus, Trash2 } from "lucide-react"
import { deleteSession, fetchSessions, type ChatSession } from "@/lib/sessionsApi"
import type { Project } from "@/lib/projectsApi"
import { deleteProject } from "@/lib/projectsApi"
import { MachineBadge } from "@/components/MachineBadge"
import { cn } from "@/lib/utils"

const RECENT_KEY = "open-go-work.recentChats"
const RECENT_MAX = 5

interface RecentChat {
  pid: number
  sid: number
  title: string
  cc: string | null
}

function readRecent(): RecentChat[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]")
    return Array.isArray(v) ? v.slice(0, RECENT_MAX) : []
  } catch {
    return []
  }
}

export function ProjectTree({
  projects,
  onChanged,
  activePid,
  activeCc,
}: {
  projects: Project[]
  /** 删除项目后刷新 App 的项目列表 */
  onChanged?: () => void
  /** URL 派生的当前项目/会话(唯一真源) */
  activePid: number | null
  activeCc: string | null
}) {
  const navigate = useNavigate()
  const [sessions, setSessions] = useState<Record<number, ChatSession[]>>({})
  const [collapsed, setCollapsed] = useState<Record<number, boolean>>({})
  const [recent, setRecent] = useState<RecentChat[]>(readRecent)

  const load = useCallback((pid: number) => {
    fetchSessions(pid)
      .then((list) => setSessions((prev) => ({ ...prev, [pid]: list })))
      .catch(() => setSessions((prev) => ({ ...prev, [pid]: [] })))
  }, [])

  // 新会话落地回执(12-05):useChat 建完广播,刷对应组让计数与新行立即可见
  useEffect(() => {
    const onCreated = (ev: Event) => {
      const pid = (ev as CustomEvent<{ pid: number }>).detail?.pid
      if (pid != null) load(pid)
    }
    window.addEventListener("ogw:session-created", onCreated)
    return () => window.removeEventListener("ogw:session-created", onCreated)
  }, [load])

  // 项目集合变化:全量轻拉(树是导航真源,宁可有数据)
  useEffect(() => {
    projects.forEach((p) => {
      if (sessions[p.id] == null) load(p.id)
    })
  }, [projects, sessions, load])

  // 会话点击:导航 + 记最近
  const pick = (pid: number, s: ChatSession) => {
    navigate(`/projects/${pid}/s/${s.cc_session_id ?? s.id}`)
    setRecent((prev) => {
      const next = [
        { pid, sid: s.id, title: s.title, cc: s.cc_session_id ?? null },
        ...prev.filter((x) => x.sid !== s.id),
      ].slice(0, RECENT_MAX)
      localStorage.setItem(RECENT_KEY, JSON.stringify(next))
      return next
    })
  }

  /** 删除会话(12-05 补桌面入口,与手机端抽屉同款语义):确认后 DELETE,
   *  重拉该组、剔最近列表;删的是当前线则换剩余首条(无则回项目页)。 */
  const remove = async (pid: number, s: ChatSession) => {
    const name = s.title || "未命名"
    if (
      !window.confirm(
        `删除会话「${name}」?消息、轮事件与 CC 转录将一并清除,不可恢复。`
      )
    )
      return
    try {
      await deleteSession(s.id)
    } catch (e) {
      window.alert(`删除失败:${e instanceof Error ? e.message : "未知错误"}`)
      return
    }
    setRecent((prev) => {
      const next = prev.filter((x) => x.sid !== s.id)
      localStorage.setItem(RECENT_KEY, JSON.stringify(next))
      return next
    })
    const rest = await fetchSessions(pid).catch(() => [] as ChatSession[])
    setSessions((prev) => ({ ...prev, [pid]: rest }))
    if (activeCc != null && s.cc_session_id === activeCc) {
      const nxt = rest[0]
      navigate(
        nxt?.cc_session_id
          ? `/projects/${pid}/s/${nxt.cc_session_id}`
          : `/projects/${pid}`,
      )
    }
  }

  const openRecent = (r: RecentChat) => {
    const s = (sessions[r.pid] ?? []).find((x) => x.id === r.sid)
    if (s && s.cc_session_id) navigate(`/projects/${r.pid}/s/${s.cc_session_id}`)
    else if (r.cc) navigate(`/projects/${r.pid}/s/${r.cc}`)
  }

  const newPid = activePid ?? projects[0]?.id ?? null

  /** 删除项目(2026-12-11 开放):二次确认列明后果——库内会话/消息级联,
   *  本地工作区挪回收站,远端机器文件不动 */
  const delProject = async (p: Project) => {
    const remote = (p as { node_id?: number | null }).node_id != null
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

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* ＋新聊天:主动作(Codex 顶部同款);落当前项目的新对话态 */}
      <button
        onClick={() =>
          newPid != null &&
          window.dispatchEvent(new CustomEvent("ogw:new-session", { detail: { pid: newPid } }))
        }
        className="mx-1 mb-2 flex items-center justify-center gap-1.5 rounded-md border border-sidebar-active px-2.5 py-2 text-[13px] font-medium text-sidebar-foreground transition-colors hover:bg-sidebar-active"
      >
        <Plus className="size-3.5" strokeWidth={2} /> 新建聊天
      </button>

      <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
        {/* 区头:项目(IA 五定稿:整块区域常驻左栏,挂在「项目」tab 行下方) */}
        <h2 className="px-2 pb-1 text-[11px] font-medium text-sidebar-muted">项目</h2>
        <div className="space-y-1">
        {projects.map((p) => {
          const list = sessions[p.id] ?? []
          const isCur = activePid === p.id
          // 折叠完全归用户控制(修正:此前当前项目强制展开,点箭头收不动)
          const open = !collapsed[p.id]
          return (
            <div key={p.id}>
              <div className="group/proj flex items-center">
                <button
                  onClick={() => setCollapsed((c) => ({ ...c, [p.id]: open }))}
                  title={open ? "收拢" : "展开"}
                  className="rounded p-0.5 text-sidebar-muted/50 transition-colors hover:bg-sidebar-active hover:text-sidebar-foreground"
                >
                  <ChevronDown
                    className={cn(
                      "size-3 transition-transform duration-200",
                      !open && "-rotate-90"
                    )}
                  />
                </button>
                <button
                  onClick={() => {
                    setCollapsed((c) => ({ ...c, [p.id]: false })) // 点名即展开
                    navigate(`/projects/${p.id}`)
                  }}
                  className={cn(
                    "ml-0.5 flex min-w-0 flex-1 items-baseline gap-1.5 truncate rounded px-1.5 py-1.5 text-left text-[13px] transition-colors",
                    isCur
                      ? "font-medium text-sidebar-foreground"
                      : "text-sidebar-muted hover:text-sidebar-foreground"
                  )}
                >
                  <span className="truncate">{p.name}</span>
                  {p.machine && p.machine.kind !== "server" && <MachineBadge machine={p.machine} className="border-sidebar-active text-sidebar-muted" />}
                  <button
                    onClick={() => void delProject(p)}
                    title="删除项目"
                    aria-label={`删除项目 ${p.name}`}
                    className="ml-auto mr-0.5 hidden shrink-0 rounded p-1 text-sidebar-muted/60 transition-colors hover:bg-sidebar-active hover:text-destructive group-hover/proj:block"
                  >
                    <Trash2 className="size-3.5" strokeWidth={1.75} />
                  </button>
                  <span className="shrink-0 text-[10px] font-normal tabular-nums text-sidebar-muted/50">
                    {list.length}
                  </span>
                </button>
                <button
                  title="项目详情(技能包/站点/流水)"
                  onClick={() => navigate(`/projects/${p.id}/d`)}
                  className="hidden shrink-0 rounded p-0.5 text-sidebar-muted/50 transition-colors hover:bg-sidebar-active hover:text-sidebar-foreground group-hover/proj:block"
                >
                  <FolderCog className="size-3.5" strokeWidth={1.75} />
                </button>
              </div>
              <div
                className={cn(
                  "grid transition-[grid-template-rows] duration-200",
                  open ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
                )}
              >
                <div className="overflow-hidden">
                  <div className="mt-0.5 space-y-0.5">
                    {list.map((s) => {
                      const active =
                        activePid === p.id && activeCc != null && s.cc_session_id === activeCc
                      return (
                        <div
                          key={s.id}
                          className={cn(
                            "group/ses flex items-center rounded-md transition-colors",
                            active ? "bg-sidebar-active" : "hover:bg-sidebar-active/50",
                          )}
                        >
                          <button
                            onClick={() => pick(p.id, s)}
                            className={cn(
                              "flex min-w-0 flex-1 items-center gap-2 truncate py-1.5 pl-5 pr-1 text-left text-[12.5px] transition-colors",
                              active
                                ? "font-medium text-sidebar-foreground"
                                : "text-sidebar-muted/80 hover:text-sidebar-foreground",
                            )}
                          >
                            <span
                              className={cn(
                                "size-1 shrink-0 rounded-full",
                                active ? "bg-primary" : "bg-sidebar-muted/40"
                              )}
                            />
                            <span className="truncate">{s.title || "未命名"}</span>
                          </button>
                          <button
                            title="删除会话"
                            aria-label={`删除会话 ${s.title || "未命名"}`}
                            onClick={() => void remove(p.id, s)}
                            className="mr-1 hidden shrink-0 rounded p-1 text-sidebar-muted/50 transition-colors hover:bg-destructive/25 hover:text-red-300 group-hover/ses:block"
                          >
                            <Trash2 className="size-3.5" strokeWidth={1.75} />
                          </button>
                        </div>
                      )
                    })}
                    {open && list.length === 0 && (
                      <p className="py-1 pl-5 text-[11px] text-sidebar-muted/50">无会话</p>
                    )}
                  </div>
                </div>
              </div>
            </div>
          )
        })}
        </div>
        {projects.length === 0 && (
          <p className="px-2 py-4 text-center text-[11px] text-sidebar-muted/60">
            还没有项目
          </p>
        )}

        {/* 最近:跨项目快进 */}
        {recent.length > 0 && (
          <div className="mt-3">
            <h2 className="px-2 pb-1 text-[11px] font-medium text-sidebar-muted">最近</h2>
            {recent.map((r) => (
              <button
                key={r.sid}
                onClick={() => openRecent(r)}
                className="flex w-full items-center gap-2 truncate rounded-md px-2 py-1.5 text-left text-[12.5px] text-sidebar-muted/80 transition-colors hover:bg-sidebar-active/50 hover:text-sidebar-foreground"
              >
                <span className="size-1 shrink-0 rounded-full bg-primary/50" />
                <span className="truncate">{r.title || "未命名"}</span>
              </button>
            ))}
          </div>
        )}
        {/* 新建项目:IA 六定稿收一级 tab 唯一入口(树底不再放重复按钮) */}
      </div>
    </div>
  )
}
