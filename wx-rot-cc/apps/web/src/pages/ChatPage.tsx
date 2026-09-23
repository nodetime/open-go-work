import { useEffect, useRef, useState } from "react"
import Markdown from "react-markdown"
import { getKey, NeedKeyError } from "@/lib/api"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import { ArrowUp, Bot, User } from "lucide-react"

interface Turn {
  role: "user" | "assistant"
  text: string
  duration?: number
}

/** 对话:网页端直接指挥数字员工——和微信聊的是同一个项目会话。 */
export function ChatPage({ projects }: { projects: Project[] }) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const endRef = useRef<HTMLDivElement>(null)

  // 默认选中当前项目
  useEffect(() => {
    if (projectId == null && projects.length > 0) {
      setProjectId((projects.find((p) => p.current) ?? projects[0]).id)
    }
  }, [projects, projectId])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [turns, busy])

  const project = projects.find((p) => p.id === projectId) ?? null

  async function send() {
    const text = input.trim()
    if (!text || busy || !project) return
    setInput("")
    setError("")
    setTurns((t) => [...t, { role: "user", text }])
    setBusy(true)
    try {
      const res = await fetch("api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
        body: JSON.stringify({ project_id: project.id, text }),
      })
      if (res.status === 401) throw new NeedKeyError()
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = (await res.json()) as { reply: string; duration_sec: number }
      setTurns((t) => [
        ...t,
        { role: "assistant", text: data.reply, duration: data.duration_sec },
      ])
    } catch (e) {
      setError(e instanceof Error ? e.message : "发送失败")
    } finally {
      setBusy(false)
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
    <div className="flex h-[calc(100dvh-8rem)] flex-col lg:h-[calc(100dvh-4.5rem)]">
      <header className="flex items-center gap-3 border-b border-border pb-3">
        <h1 className="text-xl font-semibold tracking-tight">对话</h1>
        <label className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
          {project?.has_session ? "接续会话" : "新会话"}
          <select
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
        </label>
      </header>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto py-5">
        {turns.length === 0 && (
          <div className="py-14 text-center">
            <Bot className="mx-auto size-8 text-primary/50" strokeWidth={1.5} />
            <p className="mt-3 text-sm text-muted-foreground">
              直接对「{project?.name}」项目的数字员工下指令
            </p>
            <p className="mt-1 text-xs text-muted-foreground/70">
              它能读写项目工作区、跑命令、改代码——微信里聊的和这里是同一个它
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
  )
}

function TurnBubble({ turn }: { turn: Turn }) {
  const user = turn.role === "user"
  return (
    <div className={cn("flex gap-3", user && "flex-row-reverse")}>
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
