import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react"
import Markdown from "react-markdown"
import { getKey, NeedKeyError } from "@/lib/api"
import { fetchModels, type ModelEntryItem } from "@/lib/modelsApi"
import {
  createSession,
  fetchSessionHistory,
  fetchSessionTurns,
  type TurnBlock,
  type TurnStep,
  fetchSessions,
  patchSession,
  type ChatSession,
} from "@/lib/sessionsApi"
import type { Project } from "@/lib/projectsApi"
import { FilePanel } from "@/pages/FilePanel"
import {
  fetchFile,
  fetchFiles,
  mkdir,
  removeEntry,
  saveFile,
  uploadFile,
} from "@/lib/filesApi"
import { Tip } from "@/components/charts"
import { cn } from "@/lib/utils"
import {
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  Gauge,
  PanelRight,
  Plus,
  Square,
  SquareSlash,
  XCircle,
} from "lucide-react"
import { fetchUsageContext, fmtTokens, type UsageContext } from "@/lib/usageApi"
import { fetchCommands, type CommandItem } from "@/lib/commandsApi"
import {
  approvePlan,
  cancelPlan,
  createPlan,
  getPlan,
  type PlanItem,
} from "@/lib/plansApi"

interface Turn {
  role: "user" | "assistant"
  text: string
  duration?: number
  at?: string // 发生时刻(ISO):署名行显示;历史带转录 ts,本地发送取本机
  plan?: PlanItem // 方案卡片(/plan):状态随轮询更新
  deliveries?: { channel: string; status: string; delivered_at?: string | null }[] // IM 送达回执(历史注入)
  steps?: TurnStep[] // 中间过程(事件流):折叠条展开(duration 兼轮耗时)
  turnNo?: number // 轮号(事件流会话):增量合并的对齐键
  executing?: boolean // 进行中轮(事件流已有步骤、回复未落):渲染执行区
}

/** 对话:网页指挥数字员工——项目 > 会话两级,与微信各走各线。 */
export function ChatPage({ projects }: { projects: Project[] }) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [sessionsMap, setSessionsMap] = useState<Record<number, ChatSession[]>>({})
  const [models, setModels] = useState<ModelEntryItem[]>([])
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState("")
  // 指令面板(/ 唤醒):项目可用指令清单 + 高亮行;Esc 关闭,输入变化重开
  const [commands, setCommands] = useState<CommandItem[]>([])
  const [cmdIdx, setCmdIdx] = useState(0)
  const [cmdClosed, setCmdClosed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [busySec, setBusySec] = useState(0) // 执行计时:让「它在干活」可感知
  // 翻历史不被拽走:仅当贴底(或自己刚发送)才自动跟随滚动
  const nearBottomRef = useRef(true)
  const [hasNew, setHasNew] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)
  // 历史分页:默认最近 60 条,「加载更早」逐步翻
  const [histLimit, setHistLimit] = useState(60)
  const [error, setError] = useState("")
  const [copiedAnchor, setCopiedAnchor] = useState<string | null>(null)
  const [filesOpen, setFilesOpen] = useState(false)
  const [collapsed, setCollapsed] = useState<Record<number, boolean>>(() => {
    try {
      return JSON.parse(localStorage.getItem("wxrot.projCollapsed") ?? "{}")
    } catch {
      return {}
    }
  })
  const toggleProject = (pid: number) => {
    setCollapsed((prev) => {
      const next = { ...prev, [pid]: !prev[pid] }
      localStorage.setItem("wxrot.projCollapsed", JSON.stringify(next))
      return next
    })
  }
  const [ctxUsage, setCtxUsage] = useState<UsageContext | null>(null)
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
    setHistLimit(60)
    // 分流(ADR-001 刀二):轮次视图(事件流+回执外键)优先;
    // 空则回退 CC 转录(legacy 会话)。轮次路径不随 histLimit 重载
    // (它一次取全量,before_seq 分页留待后续),避免"加载更早"触发白闪。
    fetchSessionTurns(sessionId)
      .then(async (res) => {
        if (!alive) return
        if (res.blocks.length > 0) {
          setTurns(turnsFromBlocks(res.blocks))
          fpRef.current = res.fingerprint
          return
        }
        const h = await fetchSessionHistory(sessionId, histLimit)
        if (alive) setTurns(legacyTurns(h))
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [sessionId, histLimit])

  // 自动同步(chat-sync v1):页面可见时 5s 探测,fingerprint 变了才拉取;
  // busy 也轮询——执行中过程可见(WorkBuddy 式),本地乐观 turn 由
  // _adoptServerTurn 去重(相邻同文本 user 只留服务端那份)。
  const fpRef = useRef<number | null>(null)
  useEffect(() => {
    if (sessionId == null) return
    fpRef.current = null // 切会话重置指纹(首载 effect 会回填)
    const tick = () => {
      if (document.visibilityState !== "visible") return
      fetchSessionTurns(sessionId)
        .then((res) => {
          if (res.blocks.length === 0) return
          if (fpRef.current !== null && res.fingerprint === fpRef.current) return
          fpRef.current = res.fingerprint
          setTurns((prev) => _adoptServerTurn(prev, turnsFromBlocks(res.blocks)))
          if (!nearBottomRef.current) setHasNew(true) // 读历史不拽走,浮提示
        })
        .catch(() => {})
    }
    const timer = window.setInterval(tick, 5000)
    document.addEventListener("visibilitychange", tick)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", tick)
    }
  }, [sessionId])

  // 执行计时:busy 期间每秒 +1,结束归零
  useEffect(() => {
    if (!busy) return
    setBusySec(0)
    const t = setInterval(() => setBusySec((s) => s + 1), 1000)
    return () => clearInterval(t)
  }, [busy])

  // 自动滚动:仅贴底时跟随(读历史不被拽走);历史恢复/切换后先贴底一次
  useEffect(() => {
    if (nearBottomRef.current) endRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [turns, busy])
  useEffect(() => {
    nearBottomRef.current = true
    endRef.current?.scrollIntoView()
  }, [sessionId])


  const project = projects.find((p) => p.id === projectId) ?? null
  const sessions = projectId != null ? (sessionsMap[projectId] ?? []) : []
  const session = sessions.find((s) => s.id === sessionId) ?? null
  const enabledModels = models.filter((m) => m.enabled)

  // 文件栏数据源:当前项目工作区(useMemo 稳定引用,key 切换时重挂载归零)
  const projectFileSource = useMemo(
    () =>
      projectId == null
        ? null
        : {
            files: (path: string) => fetchFiles(projectId, path),
            file: (path: string) => fetchFile(projectId, path),
            save: (path: string, content: string) => saveFile(projectId, path, content),
            upload: (path: string, f: File) => uploadFile(projectId, path, f),
            mkdir: (path: string) => mkdir(projectId, path),
            remove: (path: string) => removeEntry(projectId, path),
          },
    [projectId]
  )

  // 上下文占用:锚点变化(切会话)或新一轮回复落定(turns 长度变)时刷新
  const cc = session?.cc_session_id ?? null
  useEffect(() => {
    if (!cc) return setCtxUsage(null)
    let alive = true
    fetchUsageContext(cc)
      .then((u) => alive && setCtxUsage(u))
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [cc, turns.length])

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

  // ---- composer 能力:附件上传 / 急停杀任务 / 模型左置 ----
  const [pendingFiles, setPendingFiles] = useState<string[]>([]) // 待发附件(项目相对路径)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)

  async function uploadFiles(files: FileList | null) {
    if (!files?.length || !project) return
    for (const f of Array.from(files)) {
      const fd = new FormData()
      fd.append("file", f)
      fd.append("path", "uploads")
      try {
        const res = await fetch(`api/projects/${project.id}/upload`, {
          method: "POST",
          headers: { "X-Admin-Key": getKey() },
          body: fd,
        })
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        setPendingFiles((prev) =>
          prev.includes(`uploads/${f.name}`) ? prev : [...prev, `uploads/${f.name}`]
        )
      } catch (e) {
        setError(e instanceof Error ? e.message : `上传 ${f.name} 失败`)
      }
    }
  }

  /** 急停:掐断本地请求 + 强杀服务端全部 claude 子进程。 */
  async function killRunning() {
    abortRef.current?.abort()
    try {
      const res = await fetch("api/abort", {
        method: "POST",
        headers: { "X-Admin-Key": getKey() },
      })
      const d = (await res.json()) as { killed: number }
      setError(d.killed > 0 ? `已强制停止 ${d.killed} 个任务` : "没有进行中的任务")
    } catch {
      setError("停止请求失败")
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

  /** 轮询执行中的方案,终态落卡片(3s 一拍,running 清单空则不设拍)。 */
  useEffect(() => {
    const running = turns.filter((t) => t.plan?.status === "running")
    if (running.length === 0) return
    const timer = setInterval(() => {
      for (const t of running) {
        const pid = t.plan!.id
        void getPlan(pid)
          .then((p) =>
            setTurns((prev) =>
              prev.map((x) => (x.plan?.id === pid ? { ...x, plan: p } : x))
            )
          )
          .catch(() => {}) /* 下拍再试 */
      }
    }, 3000)
    return () => clearInterval(timer)
  }, [turns])

  function patchPlan(pid: number, p: PlanItem) {
    setTurns((prev) => prev.map((x) => (x.plan?.id === pid ? { ...x, plan: p } : x)))
  }

  /** 方案按钮动作:失败落页面提示(卡片态由成功响应更新)。 */
  const planAction = useCallback(
    async (pid: number, action: "approve" | "cancel") => {
    try {
      patchPlan(pid, action === "approve" ? await approvePlan(pid) : await cancelPlan(pid))
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败")
    }
    },
    [],
  )

  // 指令清单:项目挂载包的指令(全名 包:指令)+ 内置 /plan;面板按前缀过滤
  useEffect(() => {
    if (projectId == null) return
    fetchCommands(projectId)
      .then(setCommands)
      .catch(() => setCommands([]))
  }, [projectId])

  const allCommands = useMemo(
    () => [
      { name: "plan", pack: "", description: "先出方案,批准后执行(审批流)" },
      ...commands,
    ],
    [commands]
  )
  /** 补全前缀:指令 /、技能 #(点名包);项目级技能/连接器自动随行不在面板 */
  const cmdPrefix = (c: { kind?: string }) => (c.kind === "skill" ? "#" : "/")
  // 面板开 = 斜杠开头且未进参数阶段(出现空格即视为已在写参数)
  const cmdOpen = input.startsWith("/") && !input.slice(1).includes(" ") && !cmdClosed
  const cmdQuery = input.slice(1).toLowerCase()
  const cmdMatches = useMemo(
    () =>
      cmdQuery
        ? allCommands.filter(
            (c) =>
              c.name.toLowerCase().includes(cmdQuery) ||
              c.description.toLowerCase().includes(cmdQuery)
          )
        : allCommands,
    [allCommands, cmdQuery]
  )
  const cmdSel = cmdMatches.length ? cmdMatches[Math.min(cmdIdx, cmdMatches.length - 1)] : null
  useEffect(() => setCmdIdx(0), [input])

  async function send() {
    const text = input.trim()
    if (!text || busy || !project) return
    const planTask = text.match(/^\/plan\s+([\s\S]+)$/)
    if (planTask) {
      await sendPlan(project.id, sessionId ?? undefined, planTask[1].trim())
      return
    }
    const files = pendingFiles
    setInput("")
    setPendingFiles([])
    setError("")
    setTurns((t) => [...t, { role: "user", text, at: new Date().toISOString() }])
    nearBottomRef.current = true // 自己发的消息:无条件跟随到底
    setBusy(true)
    abortRef.current = new AbortController()
    try {
      const res = await fetch("api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
        body: JSON.stringify({
          project_id: project.id,
          text,
          attachments: files,
          ...(sessionId != null ? { session_id: sessionId } : {}),
        }),
        signal: abortRef.current.signal,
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
      setInput(text) // 失败还原输入:长指令不许丢
      setError(e instanceof Error ? e.message : "发送失败")
    } finally {
      setBusy(false)
    }
  }

  /** /plan 出方案:assistant turn 换成方案卡片(按钮审批 + 轮询)。 */
  async function sendPlan(projectId: number, sessionId: number | undefined, task: string) {
    setInput("")
    setError("")
    setBusy(true)
    setTurns((t) => [
      ...t,
      { role: "user" as const, text: `/plan ${task}`, at: new Date().toISOString() },
    ])
    try {
      const plan = await createPlan({ project_id: projectId, session_id: sessionId, text: task })
      setTurns((t) => [
        ...t,
        { role: "assistant" as const, text: "", plan, at: new Date().toISOString() },
      ])
      void loadSessions(projectId) // 新线/锚点可能刚建,刷新左侧树
    } catch (e) {
      setError(e instanceof Error ? e.message : "出方案失败")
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
    <div className="flex h-[calc(100dvh-8.75rem-env(safe-area-inset-bottom))] gap-4 lg:h-[calc(100dvh-4.5rem)]">
      {/* 会话树(新语言):项目分组 > 会话线;锚点/「有历史」字样退场,圆点即状态 */}
      <aside className="hidden w-56 shrink-0 flex-col pr-5 lg:flex">
        <div className="flex items-center justify-between px-2 pb-2">
          <h2 className="text-xs font-medium text-muted-foreground">会话</h2>
          <button
            onClick={() => void newSession()}
            disabled={projectId == null}
            className="flex items-center gap-1 rounded-full border border-border px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary disabled:opacity-40"
          >
            <Plus className="size-3" /> 新会话
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto">
          {projects.map((p) => {
            const list = sessionsMap[p.id] ?? []
            const isCur = projectId === p.id
            const open = isCur || !collapsed[p.id] // 当前项目强制展开
            return (
              <div key={p.id}>
                <div className="flex items-center">
                  <button
                    onClick={() => toggleProject(p.id)}
                    title={open ? "收拢" : "展开"}
                    className="rounded p-0.5 text-muted-foreground/50 transition-colors hover:bg-muted hover:text-foreground"
                  >
                    <ChevronDown
                      className={cn(
                        "size-3 transition-transform duration-200",
                        !open && "-rotate-90"
                      )}
                    />
                  </button>
                  <button
                    onClick={() => setProjectId(p.id)}
                    className={cn(
                      "ml-0.5 flex min-w-0 flex-1 items-baseline gap-1.5 truncate rounded px-1.5 py-1 text-left text-xs transition-colors",
                      isCur
                        ? "font-medium text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <span className="truncate">{p.name}</span>
                    <span className="shrink-0 text-[10px] font-normal tabular-nums text-muted-foreground/50">
                      {list.length}
                    </span>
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
                      {list.map((s) => (
                        <button
                          key={s.id}
                          onClick={() => pickSession(s)}
                          title={s.cc_session_id ? `${s.cc_session_id}(双击复制)` : undefined}
                          onDoubleClick={() => s.cc_session_id && void copyAnchor(s.cc_session_id)}
                          className={cn(
                            "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors",
                            sessionId === s.id
                              ? "bg-primary/10 font-medium text-primary"
                              : "text-foreground/75 hover:bg-muted/60"
                          )}
                        >
                          <span
                            className={cn(
                              "size-1.5 shrink-0 rounded-full",
                              sessionId === s.id
                                ? "bg-primary"
                                : s.has_history
                                  ? "bg-primary/40"
                                  : "bg-border"
                            )}
                          />
                          <span className="truncate">{s.title || "未命名"}</span>
                        </button>
                      ))}
                      {open && list.length === 0 && (
                        <p className="px-2.5 py-1.5 text-[11px] text-muted-foreground/60">无会话</p>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
      <header className="border-b border-border pb-2">
        {/* 第一行:会话名 + 桌面侧控件(模型/文件);锚点/双通道文案桌面专属 */}
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-medium">
              {session?.title || "新对话"}
              {session && (
                <span className="ml-1.5 hidden text-[11px] font-normal text-muted-foreground lg:inline">
                  微信各走各线
                </span>
              )}
            </div>
            {session?.cc_session_id && (
              <span
                className="hidden cursor-copy font-mono text-[10px] text-muted-foreground/70 sm:inline"
                title={`${session.cc_session_id}(双击复制)`}
                onDoubleClick={() => void copyAnchor(session.cc_session_id!)}
              >
                {copiedAnchor === session.cc_session_id ? "✓ 已复制" : session.cc_session_id.slice(0, 8)}
              </span>
            )}
          </div>
          <select
            aria-label="会话模型"
            className="hidden h-7 rounded-md border border-input bg-card px-2 text-xs disabled:opacity-40 lg:block"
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
          <button
            title="项目工作区文件"
            onClick={() => setFilesOpen((v) => !v)}
            className={cn(
              "shrink-0 rounded-md p-1.5 transition-colors",
              filesOpen
                ? "bg-primary/10 text-primary"
                : "text-muted-foreground hover:bg-muted hover:text-foreground"
            )}
          >
            <PanelRight className="size-4" strokeWidth={1.75} />
          </button>
        </div>
        {/* 移动端第二行:项目/会话/模型三个下拉收一行,字号小、不折行 */}
        <div className="mt-1.5 flex items-center gap-1.5 lg:hidden">
          <select
            aria-label="项目"
            className="h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-1.5 text-xs"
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
            className="h-7 min-w-0 flex-1 rounded-md border border-input bg-card px-1.5 text-xs"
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
          <select
            aria-label="会话模型"
            className="h-7 shrink-0 rounded-md border border-input bg-card px-1.5 text-xs disabled:opacity-40"
            value={session?.model_alias ?? ""}
            disabled={!session}
            onChange={(e) => void changeModel(e.target.value)}
          >
            <option value="">默认模型</option>
            {enabledModels.map((m) => (
              <option key={m.id} value={m.alias}>
                {m.alias}
              </option>
            ))}
          </select>
        </div>
      </header>

      <div
        ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget
          nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120
          if (nearBottomRef.current) setHasNew(false)
        }}
        className="min-h-0 min-w-0 flex-1 overflow-y-auto py-5"
      >
        {/* 消息列限宽居中:长文档最佳行宽;移动端自然全宽 */}
        <div className="mx-auto w-full max-w-3xl space-y-6 px-1 pb-1 sm:px-2">
        {turns.length >= histLimit && (
          <button
            onClick={() => setHistLimit((l) => l + 60)}
            className="mx-auto block rounded-full border border-border px-3.5 py-1.5 text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary"
          >
            加载更早
          </button>
        )}
        {turns.length === 0 && (
          <div className="py-16 text-center">
            {/* 工牌:数字员工的在场证明;示例指令即邀请行动 */}
            <div className="mx-auto flex size-12 items-center justify-center rounded-xl bg-primary text-lg font-bold text-primary-foreground">
              微
            </div>
            <h2 className="mt-3 text-base font-semibold">数字员工 · {project?.name}</h2>
            <p className="mx-auto mt-1.5 max-w-sm text-[13px] leading-relaxed text-muted-foreground">
              它能读写项目工作区、跑命令、改代码——你在微信或这里说的话,背后是同一个它。
            </p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              {["/plan 重构登录页", "#copywriting 写个标题"].map((s) => (
                <button
                  key={s}
                  onClick={() => {
                    setInput(s)
                    setCmdClosed(false)
                  }}
                  className="rounded-full border border-border bg-card px-3 py-1.5 font-mono text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => (
          <MTurnBubble key={t.turnNo ?? i} turn={t} onPlanAction={planAction} />
        ))}
        {busy && (
          <div className="flex items-center gap-2 text-[13px] text-muted-foreground">
            <span className="inline-flex gap-1">
              <Dot delay="0ms" />
              <Dot delay="160ms" />
              <Dot delay="320ms" />
            </span>
            数字员工正在执行
            <span className="tabular-nums">{busySec}s</span>
            <span className="text-muted-foreground/60">(长任务可能需要几分钟)</span>
          </div>
        )}
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <div ref={endRef} />
        {hasNew && (
          <button
            onClick={() => {
              setHasNew(false)
              endRef.current?.scrollIntoView({ behavior: "smooth" })
            }}
            className="sticky bottom-2 mx-auto mt-2 flex items-center gap-1 rounded-full bg-primary px-3.5 py-1.5 text-xs font-medium text-primary-foreground shadow-lg active:scale-95"
          >
            ↓ 有新对话
          </button>
        )}
        </div>
      </div>

      <div className="min-w-0 pt-3">
        <div className="mx-auto w-full max-w-3xl">
        {(pendingFiles.length > 0 || enabledModels.length > 0) && (
          <div className="mb-1.5 flex items-center gap-1.5 overflow-x-auto">
            {pendingFiles.map((f) => (
              <span key={f} className="flex shrink-0 items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                📎 {f.split("/").pop()}
                <button className="opacity-60 hover:opacity-100" onClick={() => setPendingFiles((p) => p.filter((x) => x !== f))}>×</button>
              </span>
            ))}
            <select
              aria-label="会话模型"
              className="ml-auto h-6 shrink-0 rounded-full border border-input bg-card px-1.5 text-[11px] text-muted-foreground"
              value={session?.model_alias ?? ""}
              onChange={(e) => void changeModel(e.target.value)}
            >
              <option value="">默认模型</option>
              {enabledModels.map((m) => (
                <option key={m.id} value={m.alias}>{m.alias}</option>
              ))}
            </select>
          </div>
        )}
        <div className="relative flex items-end gap-1.5 rounded-2xl border border-input bg-card p-1.5 pl-2 focus-within:border-primary/50">
          {/* 指令按钮:/ 显式入口(移动端无键盘也能开面板),点了往输入框插斜杠 */}
          {cmdOpen && cmdMatches.length > 0 && (
            <div className="absolute bottom-full left-0 right-0 z-10 mb-2 max-h-64 overflow-y-auto rounded-md border border-border bg-card text-xs shadow-lg">
              <p className="border-b border-border px-3 py-1.5 text-[10px] text-muted-foreground">
                指令 / · 技能 # · ↑↓ 选择 · Enter/Tab 补全 · Esc 关闭
              </p>
              {(["command", "skill"] as const).map((kind) => {
                const group = cmdMatches.filter((c) => (c.kind ?? "command") === kind)
                if (!group.length) return null
                return (
                  <div key={kind}>
                    <p className="bg-muted/40 px-3 py-1 text-[10px] font-medium text-muted-foreground">
                      {kind === "command" ? "指令 command" : "技能 skill(# 点名)"}
                    </p>
                    {group.map((c) => {
                      const i = cmdMatches.indexOf(c)
                      return (
                        <button
                          key={`${kind}:${c.pack}:${c.name}`}
                          className={cn(
                            "flex w-full items-baseline gap-2 px-3 py-2 text-left",
                            i === Math.min(cmdIdx, cmdMatches.length - 1)
                              ? "bg-muted"
                              : "hover:bg-muted/50"
                          )}
                          onClick={() => setInput(`${cmdPrefix(c)}${c.name} `)}
                        >
                          <span className="shrink-0 font-mono font-medium text-primary">
                            {cmdPrefix(c)}
                            {c.name}
                          </span>
                          <span className="min-w-0 flex-1 truncate text-muted-foreground">
                            {c.description}
                          </span>
                          {c.pack && (
                            <span className="shrink-0 rounded-sm bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                              {c.pack}
                            </span>
                          )}
                        </button>
                      )
                    })}
                  </div>
                )
              })}
            </div>
          )}
          <button
            title="指令面板"
            onClick={() => {
              setInput((v) => (v.startsWith("/") ? v : "/" + v))
              setCmdClosed(false)
            }}
            className="mb-0.5 flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-primary"
          >
            <SquareSlash className="size-4.5" strokeWidth={1.75} />
          </button>
          <textarea
            className="max-h-40 min-h-9 flex-1 resize-none bg-transparent px-1 py-2 text-[15px] outline-none"
            placeholder="给数字员工派个活"
            rows={1}
            value={input}
            onChange={(e) => {
              setInput(e.target.value)
              setCmdClosed(false)
            }}
            onKeyDown={(e) => {
              if (cmdOpen && cmdSel) {
                if (e.key === "ArrowDown") {
                  e.preventDefault()
                  setCmdIdx((i) => (i + 1) % cmdMatches.length)
                  return
                }
                if (e.key === "ArrowUp") {
                  e.preventDefault()
                  setCmdIdx((i) => (i - 1 + cmdMatches.length) % cmdMatches.length)
                  return
                }
                if (e.key === "Escape") {
                  setCmdClosed(true)
                  return
                }
                if (
                  (e.key === "Enter" || e.key === "Tab") &&
                  input !== `${cmdPrefix(cmdSel)}${cmdSel.name}`
                ) {
                  e.preventDefault() // 未构成完整指令:先补全,再 Enter 才发送
                  setInput(`${cmdPrefix(cmdSel)}${cmdSel.name} `)
                  return
                }
              }
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault()
                void send()
              }
            }}
          />
          {ctxUsage && ctxUsage.requests > 0 && (() => {
            const cachePct = Math.round(
              (ctxUsage.cache_read /
                Math.max(
                  ctxUsage.input_tokens + ctxUsage.output_tokens + ctxUsage.cache_read,
                  1
                )) * 100
            )
            return (
              <span className="group/tip relative flex shrink-0 cursor-default items-center gap-1 pr-1 text-[11px] tabular-nums text-muted-foreground">
                <Gauge className="size-3.5" strokeWidth={1.75} />
                {fmtTokens(ctxUsage.context_tokens)}
                <Tip className="right-0 left-auto translate-x-0 w-52">
                  <span className="block text-base font-semibold tabular-nums text-foreground">
                    {ctxUsage.context_tokens.toLocaleString()}
                    <span className="ml-1 text-[11px] font-normal text-muted-foreground">
                      tokens 上下文
                    </span>
                  </span>
                  <span className="mt-1 block font-mono text-[10px] text-muted-foreground">
                    {ctxUsage.model || "—"}
                  </span>
                  <span className="my-1.5 block border-t border-dashed border-border" />
                  <span className="flex justify-between">
                    <span className="text-muted-foreground">本会话请求</span>
                    <span className="tabular-nums">{ctxUsage.requests} 次</span>
                  </span>
                  <span className="flex justify-between">
                    <span className="text-muted-foreground">输入</span>
                    <span className="tabular-nums">{fmtTokens(ctxUsage.input_tokens)}</span>
                  </span>
                  <span className="flex justify-between">
                    <span className="text-muted-foreground">输出</span>
                    <span className="tabular-nums">{fmtTokens(ctxUsage.output_tokens)}</span>
                  </span>
                  <span className="mt-1.5 block">
                    <span className="flex justify-between text-[10px] text-muted-foreground">
                      <span>缓存命中</span>
                      <span className="tabular-nums">{cachePct}%</span>
                    </span>
                    <span className="mt-0.5 block h-1 overflow-hidden rounded-full bg-muted">
                      <span
                        className="block h-full rounded-full bg-primary transition-[width] duration-500"
                        style={{ width: `${cachePct}%` }}
                      />
                    </span>
                  </span>
                </Tip>
              </span>
            )
          })()}
          {/* + 上传:附件进项目 uploads/,chips 显示、随消息发送 */}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              void uploadFiles(e.target.files)
              e.target.value = ""
            }}
          />
          <button
            title="上传附件"
            onClick={() => fileInputRef.current?.click()}
            disabled={busy}
            className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40 lg:size-9"
          >
            <Plus className="size-4.5 lg:size-4" strokeWidth={2.25} />
          </button>
          {busy ? (
            <button
              title="强制停止任务"
              onClick={() => void killRunning()}
              className="flex size-10 shrink-0 items-center justify-center rounded-full bg-destructive text-destructive-foreground transition-transform hover:scale-105 active:scale-95 lg:size-9"
            >
              <Square className="size-4 fill-current lg:size-3.5" />
            </button>
          ) : (
            <button
              className={cn(
                // 圆形发送钮:手机 44px 触控,桌面 36px
                "flex size-10 shrink-0 items-center justify-center rounded-full transition-colors lg:size-9",
                input.trim()
                  ? "bg-primary text-primary-foreground hover:opacity-90"
                  : "bg-muted text-muted-foreground"
              )}
              disabled={!input.trim()}
              onClick={() => void send()}
            >
              <ArrowUp className="size-4.5 lg:size-4" strokeWidth={2.25} />
            </button>
          )}
        </div>
        <p className="mt-1.5 hidden pr-1 text-right text-[10px] text-muted-foreground/60 lg:block">
          Enter 发送 · Shift+Enter 换行 · / 指令 · # 技能点名
        </p>
        </div>
      </div>
      </div>

      {filesOpen && (
        <FilePanel
          key={project?.id ?? "none"}
          source={projectFileSource}
          onClose={() => setFilesOpen(false)}
        />
      )}
    </div>
  )
}

;const TOOL_ICONS: Array<[string, string]> = [
  ["read", "🔍"], ["edit", "🖊"], ["write", "🖊"],
  ["bash", "💻"], ["web", "🌐"],
]

/** 轮次块 → 渲染 Turn[](纯函数,可单测)。 */
function turnsFromBlocks(blocks: TurnBlock[]): Turn[] {
  const out: Turn[] = []
  for (const b of blocks) {
    if (b.prompt) out.push({ role: "user", text: b.prompt })
    const executing = !b.reply
    out.push({
      role: "assistant", text: b.reply, at: b.reply_at ?? undefined,
      deliveries: !executing && b.deliveries.length ? b.deliveries : undefined,
      steps: b.steps.length ? b.steps : undefined,
      duration: b.duration_sec || undefined,
      turnNo: b.turn_no,
      executing,
    })
  }
  return out
}

/** 段:一个轮次(user? + assistant),按 assistant.turnNo 对齐。 */
interface _Seg {
  turnNo: number
  turns: Turn[]
}

function _segments(arr: Turn[]): _Seg[] {
  const segs: _Seg[] = []
  let pending: Turn[] = []
  for (const t of arr) {
    if (t.role === "assistant") {
      segs.push({ turnNo: t.turnNo ?? -segs.length - 1, turns: [...pending, t] })
      pending = []
    } else {
      pending.push(t)
    }
  }
  return segs
}

function _sameSeg(a: _Seg, b: _Seg): boolean {
  const [ua, aa] = [a.turns[0], a.turns[a.turns.length - 1]]
  const [ub, ab] = [b.turns[0], b.turns[b.turns.length - 1]]
  return (
    ua?.text === ub?.text &&
    aa.text === ab.text &&
    aa.at === ab.at &&
    (aa.steps?.length ?? 0) === (ab.steps?.length ?? 0) &&
    (aa.deliveries?.length ?? 0) === (ab.deliveries?.length ?? 0)
  )
}

/** 服务端接管去重:本地乐观 user 与服务端回显的 user 相邻且同文本
 *  时,只留服务端那份(它带完整轮次上下文);再走引用稳定合并。 */
function _adoptServerTurn(prev: Turn[], next: Turn[]): Turn[] {
  const merged = mergeTurns(prev, next)
  const out: Turn[] = []
  for (const t of merged) {
    const last = out[out.length - 1]
    if (t.role === "user" && last?.role === "user" && last.text === t.text) {
      continue // 相邻重复 user:留后(服务端)份
    }
    out.push(t)
  }
  return out
}

/** 引用稳定合并:未变轮保留旧 Turn 引用 → memo 边界跳过重绘。 */
function mergeTurns(prev: Turn[], next: Turn[]): Turn[] {
  if (prev.length === 0) return next
  const pMap = new Map(_segments(prev).map((sg) => [sg.turnNo, sg]))
  return _segments(next).flatMap((ns) => {
    const ps = pMap.get(ns.turnNo)
    return ps && _sameSeg(ps, ns) ? ps.turns : ns.turns
  })
}

/** legacy 转录 → 渲染 Turn[](无步骤/无外键回执,时间对齐注入)。 */
function legacyTurns(h: Awaited<ReturnType<typeof fetchSessionHistory>>): Turn[] {
  return h.map((m) => ({
    role: m.role as "user" | "assistant",
    text: m.text,
    at: m.ts ?? undefined,
    deliveries: m.deliveries,
  }))
}

/** 轮次中间过程折叠条(ADR-001 刀二,Codex 式):默认收起,展开见步骤时间线。 */
function StepsDisclosure({ steps, duration }: { steps: TurnStep[]; duration?: number }) {
  const [open, setOpen] = useState(false)
  if (steps.length === 0) return null
  const icon = (k: string, tool: string): string => {
    if (k === "thinking") return "🧠"
    if (k === "tool_use") {
      const hit = TOOL_ICONS.find(([prefix]) => tool.toLowerCase().startsWith(prefix))
      return hit ? hit[1] : "⚙️"
    }
    return "📄"
  }
  return (
    <div className="mb-1.5">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 rounded-md bg-muted/60 px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted active:bg-muted/80"
      >
        <span className={cn("transition-transform", open && "rotate-90")}>▸</span>
        ⚙️ {steps.length} 个步骤
        {duration != null && duration > 0 && (
          <span className="tabular-nums opacity-70">· {duration >= 60 ? `${Math.floor(duration / 60)}m${Math.round(duration % 60)}s` : `${Math.round(duration)}s`}</span>
        )}
      </button>
      {open && (
        <ol className="mt-1 space-y-0.5 border-l border-dashed border-border pl-3">
          {steps.map((st, i) => (
            <StepRow key={st.seq ?? i} step={st} icon={icon(st.kind, st.tool)} />
          ))}
        </ol>
      )}
    </div>
  )
}

const MTurnBubble = memo(TurnBubble)

/** 单个步骤行:点击展开详情(思考全文/命令入参/工具输出)。 */
function StepRow({ step, icon: ic }: { step: TurnStep; icon: string }) {
  const [open, setOpen] = useState(false)
  const label = step.tool || (step.kind === "thinking" ? "思考" : "结果")
  const detail = step.payload || step.text
  return (
    <li className="min-w-0">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full min-w-0 items-baseline gap-1.5 rounded px-1 py-0.5 text-left text-[11px] text-muted-foreground transition-colors hover:bg-muted/50 active:bg-muted"
        title="点击查看详情"
      >
        <span className="shrink-0">{ic}</span>
        <span className="shrink-0 font-medium">{label}</span>
        <span className="truncate">{step.text || "…"}</span>
        {detail && <span className="ml-auto shrink-0 opacity-60">{open ? "收起" : "详情"}</span>}
      </button>
      {open && detail && (
        <pre className="mt-0.5 mb-1 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/50 p-2 font-mono text-[10.5px] leading-relaxed text-foreground/80">
          {detail}
        </pre>
      )}
    </li>
  )
}

/** 消息时间 IM 语感:当天只显 HH:mm,跨天补 M/d;悬停 title 看全量。 */
function fmtMsgTime(at: Date): string {
  const now = new Date()
  const sameDay =
    at.getFullYear() === now.getFullYear() &&
    at.getMonth() === now.getMonth() &&
    at.getDate() === now.getDate()
  const hm = `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`
  return sameDay ? hm : `${at.getMonth() + 1}/${at.getDate()} ${hm}`
}

/** 消息双形态:你说的 = 微信式绿气泡(右,紧凑);它交付的 = 纸面文档(左,铺开)。 */
function TurnBubble({
  turn,
  onPlanAction,
}: {
  turn: Turn
  onPlanAction: (pid: number, action: "approve" | "cancel") => Promise<void>
}) {
  const user = turn.role === "user"
  const at = turn.at ? new Date(turn.at) : null
  const [copied, setCopied] = useState(false)
  async function copyText(text: string, set: (v: boolean) => void) {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
      else {
        const ta = document.createElement("textarea")
        ta.value = text
        ta.style.position = "fixed"
        ta.style.opacity = "0"
        document.body.appendChild(ta)
        ta.select()
        document.execCommand("copy")
        ta.remove()
      }
      set(true)
      setTimeout(() => set(false), 1200)
    } catch {
      /* 复制失败静默 */
    }
  }
  if (user) {
    return (
      <div className="flex flex-col items-end">
        <p
          className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-[15px] leading-relaxed text-primary-foreground"
          title={at ? at.toLocaleString("zh-CN", { hour12: false }) : undefined}
        >
          {turn.text}
        </p>
        {/* Codex 式消息时间:每条都有,气泡下方右对齐小字 */}
        {at && (
          <span
            className="mt-0.5 pr-0.5 text-[10px] tabular-nums text-muted-foreground/60"
            title={at.toLocaleString("zh-CN", { hour12: false })}
          >
            {fmtMsgTime(at)}
          </span>
        )}
      </div>
    )
  }
  return (
    <div className="group/msg min-w-0">
      {/* meta 行:身份 · 时间 · 耗时——弱化成文档署名;右侧复制交付物 */}
      <p className="mb-1.5 flex items-baseline gap-2 text-[11px] tabular-nums text-muted-foreground">
        <span className="font-medium text-primary/80">数字员工</span>
        {at && (
          <span title={at.toLocaleString("zh-CN", { hour12: false })}>{fmtMsgTime(at)}</span>
        )}
        {turn.deliveries && turn.deliveries.length > 0 && (
          <span
            title={
              "IM 送达:" +
              turn.deliveries
                .map((d) => `${d.channel} ${d.status}${d.delivered_at ? ` · ${d.delivered_at}` : ""}`)
                .join("; ")
            }
            className={cn(
              "inline-flex items-center gap-0.5 rounded-full px-1.5 font-medium",
              turn.deliveries.every((d) => d.status === "sent")
                ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                : "bg-destructive/10 text-destructive",
            )}
          >
            {turn.deliveries.every((d) => d.status === "sent") ? "💬已送达" : "💬投递失败"}
          </span>
        )}
        {turn.duration != null && <span>{turn.duration}s</span>}
        {!turn.plan && (
          <button
            title="复制全文"
            onClick={() => void copyText(turn.text, setCopied)}
            className={cn(
              "ml-auto rounded px-1 py-0.5 text-[10px] transition-opacity",
              copied
                ? "text-primary opacity-100"
                : "opacity-50 hover:text-primary md:opacity-0 md:group-hover/msg:opacity-100"
            )}
          >
            {copied ? "已复制" : "复制"}
          </button>
        )}
      </p>
      {turn.steps && <StepsDisclosure steps={turn.steps} duration={turn.duration} />}
      {turn.plan ? (
        <PlanCard
          plan={turn.plan}
          onApprove={() => void onPlanAction(turn.plan!.id, "approve")}
          onCancel={() => void onPlanAction(turn.plan!.id, "cancel")}
        />
      ) : (
        <div className="text-[15px] leading-relaxed [&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs [&_code]:break-all [&_code]:font-mono [&_code]:text-[13px] [&_a]:break-all [&_a]:text-primary [&_a]:underline [&_p]:my-2 [&_p]:break-words [&_li]:break-words [&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:mt-4 [&_h1]:text-lg [&_h2]:mt-4 [&_h2]:font-semibold [&_h3]:mt-3 [&_h3]:font-medium [&_table]:my-2.5 [&_table]:block [&_table]:overflow-x-auto [&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground">
          <Markdown>{turn.text}</Markdown>
        </div>
      )}
    </div>
  )
}

/** 方案卡片:/plan 的产出——方案正文 + 按钮审批,执行结果随轮询追加。 */
function PlanCard({
  plan,
  onApprove,
  onCancel,
}: {
  plan: PlanItem
  onApprove: () => void
  onCancel: () => void
}) {
  const meta: Record<string, { tone: string; text: string }> = {
    pending: { tone: "text-accent-foreground", text: "📋 方案待审" },
    running: { tone: "text-muted-foreground", text: "🚀 执行中,完成后自动更新…" },
    done: { tone: "text-primary", text: "✅ 已执行" },
    failed: { tone: "text-destructive", text: "❌ 执行失败" },
    cancelled: { tone: "text-muted-foreground", text: "🗑 已取消" },
  }
  const m = meta[plan.status] ?? { tone: "text-muted-foreground", text: plan.status }
  return (
    <div className="w-full rounded-lg border border-border bg-card p-3.5">
      <div className={cn("mb-2 text-[11px] font-medium", m.tone)}>{m.text}</div>
      <Markdown>{plan.plan_text}</Markdown>
      {plan.status === "pending" && (
        <div className="mt-3 flex items-center gap-2 border-t border-dashed border-border pt-2.5">
          <button
            className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-xs text-primary-foreground transition-opacity hover:opacity-90"
            onClick={onApprove}
          >
            <CheckCircle2 className="size-3.5" /> 批准执行
          </button>
          <button
            className="inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
            onClick={onCancel}
          >
            <XCircle className="size-3.5" /> 取消
          </button>
        </div>
      )}
      {(plan.status === "done" || plan.status === "failed") && plan.result && (
        <div className="mt-3 border-t border-dashed border-border pt-2.5">
          <div className="mb-1 text-[11px] text-muted-foreground">执行结果</div>
          <Markdown>{plan.result}</Markdown>
        </div>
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
