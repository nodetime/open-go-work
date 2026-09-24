import { useEffect, useRef, useState } from "react"
import Markdown from "react-markdown"
import { getKey, NeedKeyError } from "@/lib/api"
import { fetchModels, type ModelEntryItem } from "@/lib/modelsApi"
import {
  createSession,
  fetchSessionHistory,
  fetchSessions,
  patchSession,
  type ChatSession,
} from "@/lib/sessionsApi"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import { ArrowUp, Bot, Plus, User } from "lucide-react"
import { formatFriendlyTime } from "@/lib/time"

interface Turn {
  role: "user" | "assistant"
  text: string
  duration?: number
  at?: string // 发生时刻(ISO):hover 淡入的友好时间;历史带 created_at,本地发送取本机
}

/** 对话:网页指挥数字员工——项目 > 会话两级,与微信各走各线。 */
export function ChatPage({ projects }: { projects: Project[] }) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [sessionsMap, setSessionsMap] = useState<Record<number, ChatSession[]>>({})
  const [models, setModels] = useState<ModelEntryItem[]>([])
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [copiedAnchor, setCopiedAnchor] = useState<string | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const sessionIdRef = useRef<number | null>(null)

  // 默认选中当前项目
  useEffect(() => {
    if (projectId == null && projects.length > 0) {
      setProjectId((projects.find((p) => p.current) ?? projects[0]).id)
    }
  }, [projects, projectId])

  // 拉取某项目会话列表并写回 map(失败静默,401 由全局轮询兜底)
  function loadSessions(pid: number): Promise<ChatSession[]> {
    return fetchSessions(pid)
      .then((list) => {
        setSessionsMap((prev) => ({ ...prev, [pid]: list }))
        return list
      })
      .catch(() => [] as ChatSession[])
  }

  useEffect(() => {
    sessionIdRef.current = sessionId
  }, [sessionId])

  // 左栏两级树需要各项目的会话;当前项目另在切项目时刷新
  useEffect(() => {
    if (projects.length === 0) return
    projects.forEach((p) => void loadSessions(p.id))
  }, [projects])

  // 切项目:刷新会话列表;选中会话不属于新项目时自动选其 current 线(无则 null)
  useEffect(() => {
    if (projectId == null) return
    let alive = true
    fetchSessions(projectId)
      .then((list) => {
        if (!alive) return
        setSessionsMap((prev) => ({ ...prev, [projectId]: list }))
        const cur = sessionIdRef.current
        if (cur == null || !list.some((s) => s.id === cur)) {
          setSessionId(list.find((s) => s.is_current)?.id ?? null)
        }
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [projectId])

  // 模型下拉数据(一次取全,alias 只取 enabled 条目)
  useEffect(() => {
    fetchModels()
      .then((r) => setModels(r.models))
      .catch(() => {})
  }, [])

  // 历史恢复:选中会话变化即从服务端转录拉回;无选中清空
  useEffect(() => {
    if (sessionId == null) {
      setTurns([])
      return
    }
    let alive = true
    setTurns([])
    fetchSessionHistory(sessionId)
      .then((h) => {
        if (!alive) return
        setTurns(
          h.map((m) => ({
            role: m.role as "user" | "assistant",
            text: m.text,
            at: m.created_at ?? undefined,
          }))
        )
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [sessionId])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [turns, busy])

  const project = projects.find((p) => p.id === projectId) ?? null
  const sessions = projectId != null ? (sessionsMap[projectId] ?? []) : []
  const session = sessions.find((s) => s.id === sessionId) ?? null
  const enabledModels = models.filter((m) => m.enabled)

  /** 新会话:只建并在网页侧选中,不调 select——不动微信端当前指针。 */
  async function newSession() {
    if (projectId == null) return
    try {
      const created = await createSession(projectId)
      await loadSessions(projectId)
      setSessionId(created.id)
    } catch (e) {
      setError(e instanceof Error ? e.message : "新建会话失败")
    }
  }

  /** 会话级模型切换:空值 = 清除别名,跟随默认。 */
  async function changeModel(alias: string) {
    if (!session) return
    try {
      const updated = await patchSession(session.id, { model_alias: alias || null })
      setSessionsMap((prev) => ({
        ...prev,
        [updated.project_id]: (prev[updated.project_id] ?? []).map((s) =>
          s.id === updated.id ? updated : s
        ),
      }))
    } catch (e) {
      setError(e instanceof Error ? e.message : "切换模型失败")
    }
  }

  async function send() {
    const text = input.trim()
    if (!text || busy || !project) return
    setInput("")
    setError("")
    setTurns((t) => [...t, { role: "user", text, at: new Date().toISOString() }])
    setBusy(true)
    try {
      const res = await fetch("api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
        body: JSON.stringify({
          project_id: project.id,
          text,
          ...(sessionId != null ? { session_id: sessionId } : {}),
        }),
      })
      if (res.status === 401) throw new NeedKeyError()
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = (await res.json()) as { reply: string; duration_sec: number }
      setTurns((t) => [
        ...t,
        { role: "assistant", text: data.reply, duration: data.duration_sec, at: new Date().toISOString() },
      ])
      // 无选中时后端 ensure_current 自动建线;刷新让新线与标题露出来
      void loadSessions(project.id)
    } catch (e) {
      setError(e instanceof Error ? e.message : "发送失败")
    } finally {
      setBusy(false)
    }
  }

  /** 点其他项目分组下的会话:连项目一起切;切项目 effect 会保留仍有效的选中。 */
  function pickSession(target: ChatSession) {
    if (target.project_id !== projectId) setProjectId(target.project_id)
    setSessionId(target.id)
  }

  /** 双击复制会话锚点:clipboard API 优先,非安全上下文(http)退 execCommand。 */
  async function copyAnchor(id: string) {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(id)
      } else {
        const ta = document.createElement("textarea")
        ta.value = id
        ta.style.position = "fixed"
        ta.style.opacity = "0"
        document.body.appendChild(ta)
        ta.select()
        document.execCommand("copy")
        ta.remove()
      }
      setCopiedAnchor(id)
      setTimeout(() => setCopiedAnchor((c) => (c === id ? null : c)), 1200)
    } catch {
      /* 复制失败静默:悬停 title 仍有全量可手抄 */
    }
  }

  if (projects.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
        还没有项目;先在微信给机器人发一条消息,或到「项目」页新建。
      </div>
    )
  }

  return (
    <div className="flex h-[calc(100dvh-8rem)] gap-6 lg:h-[calc(100dvh-4.5rem)]">
      {/* 会话树:项目分组 > 会话线,历史持久在服务端转录 */}
      <aside className="hidden w-52 shrink-0 flex-col border-r border-border pr-4 lg:flex">
        <div className="flex items-center justify-between px-2 pb-2">
          <h2 className="text-xs font-medium text-muted-foreground">会话</h2>
          <button
            onClick={() => void newSession()}
            disabled={projectId == null}
            className="flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
          >
            <Plus className="size-3" /> 新会话
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto">
          {projects.map((p) => (
            <div key={p.id}>
              <button
                onClick={() => setProjectId(p.id)}
                className="w-full truncate rounded-sm px-2 py-1 text-left text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
              >
                {p.name}
              </button>
              <div className="space-y-0.5">
                {(sessionsMap[p.id] ?? []).map((s) => (
                  <button
                    key={s.id}
                    onClick={() => pickSession(s)}
                    className={cn(
                      "w-full rounded-md px-3 py-1.5 text-left text-sm transition-colors",
                      sessionId === s.id
                        ? "bg-primary/10 font-medium text-primary"
                        : "text-foreground/75 hover:bg-muted"
                    )}
                  >
                    <div className="truncate">{s.title || "未命名"}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-muted-foreground">
                      <span
                        className={cn(
                          "size-1.5 rounded-full",
                          s.has_history ? "bg-primary/60" : "bg-border"
                        )}
                      />
                      {s.has_history ? "有历史" : "新"}
                      {s.cc_session_id && (
                        <span
                          className="cursor-copy font-mono"
                          title={`${s.cc_session_id}(双击复制)`}
                          onDoubleClick={() => void copyAnchor(s.cc_session_id!)}
                        >
                          {copiedAnchor === s.cc_session_id
                            ? "✓ 已复制"
                            : `${s.cc_session_id.slice(0, 8)}…`}
                        </span>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
      <header className="flex flex-wrap items-center gap-3 border-b border-border pb-3">
        <h1 className="text-xl font-semibold tracking-tight">对话</h1>
        <select
          aria-label="会话模型"
          className="h-8 rounded-md border border-input bg-card px-2 text-xs disabled:opacity-40"
          value={session?.model_alias ?? ""}
          disabled={!session}
          onChange={(e) => void changeModel(e.target.value)}
        >
          <option value="">跟随默认</option>
          {enabledModels.map((m) => (
            <option key={m.id} value={m.alias}>
              {m.alias}
            </option>
          ))}
          {session?.model_alias && !enabledModels.some((m) => m.alias === session.model_alias) && (
            <option value={session.model_alias}>{session.model_alias}</option>
          )}
        </select>
        <label className="ml-auto flex items-center gap-2 text-xs text-muted-foreground lg:hidden">
          <select
            aria-label="项目"
            className="h-8 rounded-md border border-input bg-card px-2 text-xs"
            value={projectId ?? ""}
            onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : null)}
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <select
            aria-label="会话"
            className="h-8 max-w-28 rounded-md border border-input bg-card px-2 text-xs"
            value={sessionId ?? ""}
            onChange={(e) => setSessionId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">自动新线</option>
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title || "未命名"}
              </option>
            ))}
          </select>
        </label>
        <span className="ml-auto hidden items-center gap-1.5 text-[11px] text-muted-foreground lg:flex">
          {project?.name} · {session?.title ?? "自动新线"} · 微信各走各线
          {session?.cc_session_id && (
            <span
              className="cursor-copy font-mono"
              title={`${session.cc_session_id}(双击复制)`}
              onDoubleClick={() => void copyAnchor(session.cc_session_id!)}
            >
              ·{" "}
              {copiedAnchor === session.cc_session_id
                ? "✓ 已复制"
                : `${session.cc_session_id.slice(0, 8)}…`}
            </span>
          )}
        </span>
      </header>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto py-5">
        {turns.length === 0 && (
          <div className="py-14 text-center">
            <Bot className="mx-auto size-8 text-primary/50" strokeWidth={1.5} />
            <p className="mt-3 text-sm text-muted-foreground">
              直接对「{project?.name}」项目的数字员工下指令
            </p>
            <p className="mt-1 text-xs text-muted-foreground/70">
              它能读写项目工作区、跑命令、改代码——微信和网页各走各线,背后是同一个它
            </p>
          </div>
        )}
        {turns.map((t, i) => (
          <TurnBubble key={i} turn={t} />
        ))}
        {busy && (
          <div className="flex gap-3">
            <Avatar role="assistant" />
            <div className="rounded-md border border-border bg-card px-4 py-3 text-sm text-muted-foreground">
              <span className="inline-flex gap-1">
                <Dot delay="0ms" />
                <Dot delay="160ms" />
                <Dot delay="320ms" />
              </span>
              <span className="ml-2">正在执行(长任务可能需要几分钟)</span>
            </div>
          </div>
        )}
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <div ref={endRef} />
      </div>

      <div className="border-t border-border pt-3">
        <div className="flex items-end gap-2 rounded-md border border-input bg-card p-2 focus-within:border-primary/50">
          <textarea
            className="max-h-40 min-h-9 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm outline-none"
            placeholder={`对 ${project?.name ?? ""} 项目下指令…(Enter 发送,Shift+Enter 换行)`}
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault()
                void send()
              }
            }}
          />
          <button
            className={cn(
              "flex size-8 shrink-0 items-center justify-center rounded-md transition-colors",
              input.trim() && !busy
                ? "bg-primary text-primary-foreground hover:opacity-90"
                : "bg-muted text-muted-foreground"
            )}
            disabled={!input.trim() || busy}
            onClick={() => void send()}
          >
            <ArrowUp className="size-4" />
          </button>
        </div>
      </div>
      </div>
    </div>
  )
}

function TurnBubble({ turn }: { turn: Turn }) {
  const user = turn.role === "user"
  const friendly = turn.at ? formatFriendlyTime(turn.at) : ""
  return (
    <div className={cn("group flex gap-3", user && "flex-row-reverse")}>
      <Avatar role={turn.role} />
      <div
        className={cn(
          "max-w-[85%] rounded-md px-4 py-3 text-sm leading-relaxed",
          user
            ? "bg-primary/10 text-foreground"
            : "border border-border bg-card [&_pre]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs [&_code]:font-mono [&_code]:text-[13px] [&_p]:my-1.5 [&_ul]:my-1.5 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-1.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:mt-3 [&_h2]:mt-3 [&_h3]:mt-2.5 [&_a]:text-primary [&_a]:underline"
        )}
      >
        {user ? (
          <p className="whitespace-pre-wrap break-words">{turn.text}</p>
        ) : (
          <Markdown>{turn.text}</Markdown>
        )}
        {!user && turn.duration != null && (
          <p className="mt-2 border-t border-dashed border-border pt-1.5 text-[10px] tabular-nums text-muted-foreground">
            {turn.duration}s
          </p>
        )}
      </div>
      {/* hover 时间:气泡外侧淡入(Codex 桌面端体验),小屏隐藏;title 悬停看全量 */}
      {friendly && (
        <span
          className={cn(
            "hidden w-24 shrink-0 self-center text-[10px] tabular-nums text-muted-foreground opacity-0 transition-opacity duration-200 group-hover:opacity-100 md:block",
            user ? "text-right" : "text-left"
          )}
          title={turn.at ? new Date(turn.at).toLocaleString() : undefined}
        >
          {friendly}
        </span>
      )}
    </div>
  )
}

function Avatar({ role }: { role: "user" | "assistant" }) {
  const user = role === "user"
  return (
    <div
      className={cn(
        "flex size-7 shrink-0 items-center justify-center rounded-md",
        user ? "bg-secondary text-secondary-foreground" : "bg-primary text-primary-foreground"
      )}
    >
      {user ? (
        <User className="size-3.5" strokeWidth={2} />
      ) : (
        <Bot className="size-3.5" strokeWidth={2} />
      )}
    </div>
  )
}

function Dot({ delay }: { delay: string }) {
  return (
    <span
      className="size-1.5 animate-bounce rounded-full bg-primary/60 [animation-duration:1.2s]"
      style={{ animationDelay: delay }}
    />
  )
}
