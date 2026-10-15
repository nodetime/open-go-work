import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react"
import type { PointerEvent as ReactPointerEvent } from "react"
import Markdown from "react-markdown"
import { getKey, NeedKeyError } from "@/lib/api"
import { fetchModels, type ModelEntryItem } from "@/lib/modelsApi"
import {
  createSession,
  deleteSession,
  fetchSessionHistory,
  fetchSessionTurns,
  type TurnBlock,
  type TurnStep,
  fetchSessions,
  fetchCcLink,
  patchSession,
  rewindSession,
  type CcLink,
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

import { cn } from "@/lib/utils"
import {
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  Gauge,
  PanelRight,
  Pencil,
  Plus,
  Square,
  SquareSlash,
  Trash2,
  XCircle,
  Zap,
  FileText,
  Maximize2,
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
import { adoptServerTurns, type Turn } from "@/lib/turns"
import { clipboardFiles } from "@/lib/clipboard"
import { extractAttach, stripAttachInjection } from "@/lib/attach"
import { ApprovalCard } from "@/components/ApprovalCard"
import { DocViewer } from "@/components/DocViewer"

/** 对话:网页指挥数字员工——项目 > 会话两级,与微信各走各线。 */
export function ChatPage({ projects }: { projects: Project[] }) {
  // 项目/会话跟视图(wxrot.view)同款持久:刷新/重进不回默认,停在原地
  const [projectId, setProjectId] = useState<number | null>(() =>
    numberOrNull(localStorage.getItem("wxrot.chatProject")))
  const [sessionId, setSessionId] = useState<number | null>(() =>
    numberOrNull(localStorage.getItem("wxrot.chatSession")))
  const [sessionsMap, setSessionsMap] = useState<Record<number, ChatSession[]>>({})
  const [models, setModels] = useState<ModelEntryItem[]>([])
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState("")
  // 指令面板(/ 唤醒):项目可用指令清单 + 高亮行;Esc 关闭,输入变化重开
  const [commands, setCommands] = useState<CommandItem[]>([])
  const [cmdIdx, setCmdIdx] = useState(0)
  const [cmdClosed, setCmdClosed] = useState(false)
  // Codex 式并发发送:进行中仍可输入可发送(后端长驻池排队,ADR-004),
  // 计数归零才空闲——busy 从这里派生,不再一票锁死输入区
  const [inflight, setInflight] = useState(0)
  // busy 不止本地 HTTP 在途:后台方案 running 与微信链路任务都算——
  // AI 活着界面就要有执行指示与停止钮;微信任务在服务端跑,只能问
  // /api/im-busy(「微信发消息干活,网页装死没停止钮」是实报缺陷)
  const [imBusy, setImBusy] = useState(false)
  const [imTask, setImTask] = useState("")
  useEffect(() => {
    let alive = true
    const tick = () =>
      fetch("api/im-busy", { headers: { "X-Admin-Key": getKey() } })
        .then((r) => (r.ok ? r.json() : null))
        .then((d: { busy?: boolean; running?: { text?: string }[] } | null) => {
          if (!alive || !d) return
          setImBusy(!!d.busy)
          setImTask(d.running?.find((x) => x.text)?.text ?? "")
        })
        .catch(() => {})
    tick()
    const t = setInterval(tick, 3000)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [])
  const busy =
    inflight > 0 ||
    imBusy ||
    turns.some((t) => t.plan?.status === "running")
  const [busySec, setBusySec] = useState(0) // 执行计时:让「它在干活」可感知
  // 翻历史不被拽走:仅当贴底(或自己刚发送)才自动跟随滚动
  const nearBottomRef = useRef(true)
  const lastSessionRef = useRef<number | null>(null) // 区分切会话与翻页(翻页不清屏)
  // /plan 未选会话发起:后端建新线,锚定后首载走 adopt(不清屏不替换,
  // 保住乐观 plan 卡)——否则卡被顶掉,批准按钮与 running 轮询全丢
  const anchorAdoptRef = useRef(false)
  const [hasNew, setHasNew] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)
  // 历史分页:默认最近 60 条,「加载更早」逐步翻(仅 legacy 转录路径;
  // 轮次路径一次取全量,before_seq 分页留待后续)
  const [histLimit, setHistLimit] = useState(60)
  const [histMode, setHistMode] = useState<"turns" | "legacy">("legacy")
  // 轮次路径的「加载更早」翻页游标(legacy 走 histLimit 重拉,两套不混)
  const [turnsMore, setTurnsMore] = useState<{ oldest: number | null; more: boolean }>({
    oldest: null,
    more: false,
  })
  const [loadingEarlier, setLoadingEarlier] = useState(false)
  const loadingRef = useRef(false) // 触顶自动加载的防抖(scroll 事件密集)
    const [error, setError] = useState("")
  const errTimerRef = useRef<number>(0) // 错误条自动消退计时器

  /** 失败/提示消息:8s 自动消失——瞬时网络错误不许粘屏(手机端 "Load failed" 实报)。 */
  function flashMsg(msg: string) {
    setError(msg)
    window.clearTimeout(errTimerRef.current)
    errTimerRef.current = window.setTimeout(() => setError(""), 8000)
  }
  useEffect(() => () => window.clearTimeout(errTimerRef.current), [])

  /** 异常文案:fetch 网络失败在 iOS Safari 是 TypeError "Load failed",翻成人话。 */
  function errText(e: unknown, fallback: string): string {
    if (e instanceof TypeError) return "网络波动,请重试"
    return e instanceof Error && e.message ? e.message : fallback
  }
  const [copiedAnchor, setCopiedAnchor] = useState<string | null>(null)
  const [filesOpen, setFilesOpen] = useState(false)
  // 会话行内改名:编辑态只留输入框(点铅笔进入),Enter/blur 提交、Esc 取消
  const [renaming, setRenaming] = useState<number | null>(null)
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
  const inputRef = useRef<HTMLTextAreaElement>(null)

  // 项目落位:无选中或选中已被删(持久值过期)→ 回默认当前项目
  useEffect(() => {
    if (projects.length === 0) return
    if (projectId == null || !projects.some((p) => p.id === projectId)) {
      setProjectId((projects.find((p) => p.current) ?? projects[0]).id)
    }
  }, [projects, projectId])

  // 持久跟写:选中项变化即落盘(会话过期由上面拉列表的 effect 兜底重选)
  useEffect(() => {
    projectId == null
      ? localStorage.removeItem("wxrot.chatProject")
      : localStorage.setItem("wxrot.chatProject", String(projectId))
  }, [projectId])
  useEffect(() => {
    sessionId == null
      ? localStorage.removeItem("wxrot.chatSession")
      : localStorage.setItem("wxrot.chatSession", String(sessionId))
  }, [sessionId])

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

  // 输入框随内容自动长高(上限内不滚);清空/发送后自然回落
  useEffect(() => {
    const el = inputRef.current
    if (el) {
      el.style.height = "auto"
      el.style.height = `${el.scrollHeight}px`
    }
  }, [input])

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

  // 模型下拉数据(一次取全,alias 只取 enabled 条目)。App 对已访问
  // 视图保活不卸载:设置页改了模型目录,回对话页还是旧清单——下拉
  // 聚焦时按节流重拉
  const modelsFetchedAt = useRef(0)
  const refreshModels = useCallback(() => {
    if (Date.now() - modelsFetchedAt.current < 5000) return
    modelsFetchedAt.current = Date.now()
    fetchModels()
      .then((r) => setModels(r.models))
      .catch(() => {})
  }, [])
  useEffect(() => {
    refreshModels()
  }, [refreshModels])

  // 模型菜单(输入框内右下角,学 Claude app 的「⚡快速 ▾」):开合 + 点外收起
  const [modelMenu, setModelMenu] = useState(false)
  const modelMenuRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!modelMenu) return
    const close = (e: MouseEvent) => {
      if (!modelMenuRef.current?.contains(e.target as Node)) setModelMenu(false)
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [modelMenu])

  // 上下文弹卡(输入框右下角 Gauge,同款交互):点开看构成明细
  const [ctxMenu, setCtxMenu] = useState(false)
  const ctxMenuRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!ctxMenu) return
    const close = (e: MouseEvent) => {
      if (!ctxMenuRef.current?.contains(e.target as Node)) setCtxMenu(false)
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [ctxMenu])

  // 历史恢复:选中会话变化即从服务端转录拉回;无选中清空。
  // 重置 histLimit 独立成 effect——放在加载 effect 里会自我重置:
  // 翻页 60→120 → effect 重跑置回 60 → 再重跑,翻页永不生效。
  useEffect(() => {
    setHistLimit(60)
  }, [sessionId])
  useEffect(() => {
    if (sessionId == null) {
      setTurns([])
      return
    }
    let alive = true
    // 翻页(histLimit 变化)不清屏:保留旧内容直到新数据回来,
    // 否则 feed 流触顶自动加载每页都白闪一次
    if (lastSessionRef.current !== sessionId) {
      lastSessionRef.current = sessionId
      if (!anchorAdoptRef.current) {
        setTurns([])
        // 翻页游标一并重置:旧会话的 oldest/more 带进新会话,切换瞬间的
        // 触顶 scroll 会拿旧游标把新会话全量"翻页"前插——时间线整份翻倍
        setTurnsMore({ oldest: null, more: false })
        loadingRef.current = false // 上会话的触顶锁不带到新会话
      }
    }
    // 分流(ADR-001 刀二):轮次视图(事件流+回执外键)优先;
    // 空则回退 CC 转录(legacy 会话),转录路径支持 histLimit 翻页。
    fetchSessionTurns(sessionId)
      .then(async (res) => {
        if (!alive) return
        if (res.blocks.length > 0) {
          setHistMode("turns")
          const blocks = turnsFromBlocks(res.blocks)
          // plan 锚定新线:adopt 合并——整组替换会顶掉乐观 plan 卡(批准
          // 按钮的载体);普通切会话仍是干净替换
          setTurns(anchorAdoptRef.current
            ? (prev) => adoptServerTurns(prev, blocks)
            : blocks)
          setTurnsMore({ oldest: res.oldest_seq ?? null, more: !!res.has_more })
          fpRef.current = res.fingerprint
          loadingRef.current = false
          setLoadingEarlier(false)
          return
        }
        setHistMode("legacy")
        const h = await fetchSessionHistory(sessionId, histLimit)
        if (alive) {
          setTurns(legacyTurns(h))
          loadingRef.current = false // legacy 触顶翻页的 loading 在此收口
          setLoadingEarlier(false)
        }
      })
      .catch(() => {})
      .finally(() => {
        anchorAdoptRef.current = false // 锚定只对首个响应生效
      })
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
    let alive = true
    const tick = () => {
      if (document.visibilityState !== "visible") return
      fetchSessionTurns(sessionId)
        .then((res) => {
          // 切会话瞬间的在途响应不许落新视图(串台 + 指纹污染)
          if (!alive || sessionIdRef.current !== sessionId) return
          if (res.blocks.length === 0) return
          if (fpRef.current !== null && res.fingerprint === fpRef.current) return
          fpRef.current = res.fingerprint
          setTurns((prev) => adoptServerTurns(prev, turnsFromBlocks(res.blocks)))
          if (!nearBottomRef.current) setHasNew(true) // 读历史不拽走,浮提示
        })
        .catch(() => {})
    }
    const timer = window.setInterval(tick, 5000)
    document.addEventListener("visibilitychange", tick)
    return () => {
      alive = false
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


  // 模式切换(CC 原生 Shift+Tab 同款):Plan 模式下任何消息都走「先方案
  // 后执行」;批准即全权限跑(auto 窗)。徽标可点(手机无快捷键)。
  const [planMode, setPlanMode] = useState(false)
  // 会话模式标记(输入框徽标数据源):有待批/执行中的 plan 即 Plan 工作流
  const planActive = turns.some(
    (t) => t.plan?.status === "pending" || t.plan?.status === "running")
  const planOn = planMode || planActive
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
            projectId, // 有它文件栏才出「仓库」tab(人类 git 操作)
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

  // CC 长链接状态(ADR-004 池的观察口):5s 心跳,切会话即换锚重拉
  const [ccLink, setCcLink] = useState<CcLink | null>(null)
  useEffect(() => {
    if (!cc) return setCcLink(null)
    let alive = true
    const tick = () => fetchCcLink(cc).then((l) => alive && setCcLink(l)).catch(() => {})
    tick()
    const t = setInterval(tick, 5000)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [cc])

  /** 轮次路径的「加载更早」:按 oldest_seq 游标取上一页前插,锚定视口。 */
  async function loadEarlierTurns() {
    if (sessionId == null || loadingRef.current || turnsMore.oldest == null) return
    const sid = sessionId // 发起时刻的会话:响应回来时已切走则丢弃
    const el = scrollRef.current
    const prevHeight = el?.scrollHeight ?? 0
    const prevTop = el?.scrollTop ?? 0
    loadingRef.current = true
    setLoadingEarlier(true)
    try {
      const res = await fetchSessionTurns(sid, 200, turnsMore.oldest)
      if (sessionIdRef.current !== sid) return // 切会话竞态:旧响应不落新视图
      if (res.blocks.length > 0) {
        setTurns((prev) => [...turnsFromBlocks(res.blocks), ...prev])
        setTurnsMore({ oldest: res.oldest_seq ?? null, more: !!res.has_more })
        // 视口锚定:前插后把 scrollTop 补上插入的高度——用户看到的内容
        // 不动,继续上滑才露出更早(否则视口跳到新页顶部)
        requestAnimationFrame(() => {
          if (el) el.scrollTop = el.scrollHeight - prevHeight + prevTop
        })
      } else {
        setTurnsMore({ oldest: turnsMore.oldest, more: false })
      }
    } catch {
      flashMsg("加载更早失败,再上滑重试")
    } finally {
      loadingRef.current = false
      setLoadingEarlier(false)
    }
  }

  /** 回滚后重拉当前会话轮次:整份替换,不走 mergeTurns——被裁掉的更早
   *  轮必须从视图消失(前缀保留逻辑恰恰会把它留下来)。指纹回填,
   *  5s 轮询不再重复拉。 */
  const reloadTurns = useCallback(async () => {
    const sid = sessionIdRef.current
    if (sid == null) return
    try {
      const res = await fetchSessionTurns(sid)
      if (sessionIdRef.current !== sid) return
      if (res.blocks.length > 0) {
        setHistMode("turns")
        setTurns(turnsFromBlocks(res.blocks))
        setTurnsMore({ oldest: res.oldest_seq ?? null, more: !!res.has_more })
        fpRef.current = res.fingerprint
      }
    } catch {
      /* 回滚已成功、仅刷新失败:5s 轮询兜底,不打扰 */
    }
  }, [])

  /** 长按菜单触发的回滚:确认在 TurnBubble 侧;失败 409/404 detail 上屏。 */
  const rewindTo = useCallback(
    async (turnNo: number, text: string) => {
      const sid = sessionIdRef.current
      if (sid == null) return
      try {
        await rewindSession(sid, turnNo, text)
        await reloadTurns()
      } catch (e) {
        flashMsg(errText(e, "回滚失败"))
      }
    },
    [reloadTurns],
  )

  /** 新会话:只建并在网页侧选中,不调 select——不动微信端当前指针。 */
  async function newSession() {
    if (projectId == null) return
    try {
      const created = await createSession(projectId)
      await loadSessions(projectId)
      setSessionId(created.id)
    } catch (e) {
      flashMsg(errText(e, "新建会话失败"))
    }
  }

  // ---- composer 能力:附件暂存 / 急停杀任务 / 模型左置 ----
  // Codex 桌面端模式:选文件只进内存暂存,点发送才真正上传——不发=零上传
  // 零孤儿(旧实现选完就落服务器,消息不发就留下孤儿文件)
  const [pending, setPending] = useState<File[]>([]) // 暂存附件(未上传)
  const fileInputRef = useRef<HTMLInputElement>(null)
  // 并发期各请求自带 controller;急停全掐——服务端 abort 才是停止的真源
  const abortsRef = useRef(new Set<AbortController>())
  // 切项目清暂存:还没上传,清掉零残留
  useEffect(() => {
    setPending([])
  }, [projectId])

  /** 附件暂存(纯本地,不落服务器);同名同大小去重。
   *  入口三合一:文件选择器 / 剪贴板粘贴 / 拖放——粘贴截图自动命名,
   *  文本不拦截(默认进输入框,能粘多少粘多少)。 */
  function stageFiles(files: FileList | File[] | null) {
    if (!files?.length) return
    setPending((prev) => {
      const known = new Set(prev.map((f) => `${f.name}:${f.size}`))
      return [...prev, ...Array.from(files).filter(
        (f) => !known.has(`${f.name}:${f.size}`))]
    })
  }

  /** 剪贴板/拖放的文件入暂存;超限就地提示(不吓人,其余照收)。 */
  function stageFromDataTransfer(dt: DataTransfer | null) {
    const { files, rejects } = clipboardFiles(dt)
    if (files.length) stageFiles(files)
    if (rejects.length) flashMsg(`没接住:${rejects.join("、")}`)
  }

  /** 发送时刻上传暂存附件:任一失败则整条消息不发(pending 保留可重试)。 */
  async function uploadPending(pid: number): Promise<string[]> {
    const paths: string[] = []
    const failed: string[] = []
    for (const f of pending) {
      const fd = new FormData()
      fd.append("file", f)
      try {
        const res = await fetch(`api/projects/${pid}/upload`, {
          method: "POST",
          headers: { "X-Admin-Key": getKey() },
          body: fd,
        })
        if (res.status === 401) throw new NeedKeyError() // key 失效进 KeyGate
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const d = (await res.json()) as { path: string }
        paths.push(d.path)
      } catch (e) {
        if (e instanceof NeedKeyError) throw e
        failed.push(f.name) // 累积:多文件失败一次报全
      }
    }
    if (failed.length) throw new Error(`附件上传失败:${failed.join("、")}`)
    return paths
  }

  /** 急停:掐断本地请求 + 强杀服务端全部 claude 子进程。 */
  async function killRunning() {
    for (const c of abortsRef.current) c.abort()
    try {
      const res = await fetch("api/abort", {
        method: "POST",
        headers: { "X-Admin-Key": getKey() },
      })
      if (res.status === 401) throw new NeedKeyError()
      if (!res.ok) throw new Error(`HTTP ${res.status}`) // 失败响应无 killed 字段,别谎报"没有任务"
      const d = (await res.json()) as { killed: number }
      flashMsg(d.killed > 0 ? `已强制停止 ${d.killed} 个任务` : "没有进行中的任务")
    } catch (e) {
      if (e instanceof NeedKeyError) throw e // 401 交给 KeyGate 流程
      flashMsg("停止请求失败")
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
      flashMsg(errText(e, "切换模型失败"))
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
      flashMsg(errText(e, "操作失败"))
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
    if (!text || !project) return // busy 不再拦截:进行中发送=池内排队
    const planTask = text.match(/^\/plan\s+([\s\S]+)$/)
    if (planTask || planMode) {
      const task = planTask ? planTask[1].trim() : text
      setPlanMode(false) // 一次方案流即回对话模式(像 CC 原生 plan→default)
      await sendPlan(project.id, sessionId ?? undefined, task)
      return
    }
    const files = pending
    setInput("")
    setPending([])
    setError("")
    setTurns((t) => [...t, { role: "user", text, at: new Date().toISOString() }])
    nearBottomRef.current = true // 自己发的消息:无条件跟随到底
    setInflight((n) => n + 1)
    const ctrl = new AbortController()
    abortsRef.current.add(ctrl)
    try {
      // 发送时刻才上传附件(Codex 式):上传与消息同事务,任一失败整条不发
      const attachments = await uploadPending(project.id)
      const res = await fetch("api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
        body: JSON.stringify({
          project_id: project.id,
          text,
          attachments,
          ...(sessionId != null ? { session_id: sessionId } : {}),
        }),
        signal: ctrl.signal,
      })
      if (res.status === 401) throw new NeedKeyError()
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = (await res.json()) as { reply: string; duration_sec: number }
      setTurns((t) => {
        // 竞态守卫:轮询可能已把本轮接回(executing 半轮)——回复落进
        // 该轮,不再叠一条(叠了就是孤儿段,时间线双份)
        const last = t[t.length - 1]
        if (last?.role === "assistant" && last.turnNo != null && last.executing) {
          return t.map((x) => (x === last
            ? { ...x, text: data.reply, duration: data.duration_sec, executing: false }
            : x))
        }
        return [...t, {
          role: "assistant", text: data.reply, duration: data.duration_sec,
          at: new Date().toISOString(),
        }]
      })
      // 无选中时后端 ensure_current 自动建线;刷新让新线与标题露出来
      void loadSessions(project.id)
    } catch (e) {
      setInput(text) // 失败还原输入:长指令不许丢
      setPending(files) // 暂存附件还原:File 还在内存,零丢失零重传
      // 乐观 user 移除:残留会呈"已发出"假象,重发后还会双份
      setTurns((prev) => {
        const i = prev.findIndex(
          (t) => t.role === "user" && t.turnNo == null && t.text === text)
        return i >= 0 ? prev.filter((_, j) => j !== i) : prev
      })
      if (e instanceof Error && e.name === "AbortError") {
        flashMsg("已强制停止") // 急停触发的中断不是失败,不吓人
      } else {
        flashMsg(errText(e, "发送失败"))
      }
    } finally {
      abortsRef.current.delete(ctrl)
      setInflight((n) => Math.max(0, n - 1))
    }
  }

  /** /plan 出方案:assistant turn 换成方案卡片(按钮审批 + 轮询)。 */
  async function sendPlan(projectId: number, sessionId: number | undefined, task: string) {
    setInput("")
    setError("")
    setInflight((n) => n + 1)
    setTurns((t) => [
      ...t,
      { role: "user" as const, text: `/plan ${task}`, at: new Date().toISOString() },
    ])
    try {
      const plan = await createPlan({ project_id: projectId, session_id: sessionId, text: task })
      // 未选会话发起:后端建了新线,锚定它——5s 事件轮询才启动(热 plan
      // 后台跑,轮询是 jsonl 流唯一上屏通道);已有选中线则不动
      if (sessionId == null && plan.chat_session_id != null) {
        anchorAdoptRef.current = true
        setSessionId(plan.chat_session_id)
      }
      setTurns((t) => {
        // 竞态守卫:轮询已接回 plan 半轮(executing)时,卡片挂进该轮
        const last = t[t.length - 1]
        if (last?.role === "assistant" && last.turnNo != null && last.executing) {
          return t.map((x) => (x === last ? { ...x, plan } : x))
        }
        return [...t, {
          role: "assistant" as const, text: "", plan, at: new Date().toISOString(),
        }]
      })
      void loadSessions(projectId) // 新线/锚点可能刚建,刷新左侧树
    } catch (e) {
      flashMsg(errText(e, "出方案失败"))
    } finally {
      setInflight((n) => Math.max(0, n - 1))
    }
  }

  /** 点其他项目分组下的会话:连项目一起切;切项目 effect 会保留仍有效的选中。 */
  function pickSession(target: ChatSession) {
    if (target.project_id !== projectId) setProjectId(target.project_id)
    setSessionId(target.id)
  }

  /** 删除会话(全清):确认后走 DELETE;删的是当前线则自动换到剩余首条。 */
  async function removeSession(s: ChatSession) {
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
      flashMsg(errText(e, "删除失败"))
      return
    }
    const rest = await loadSessions(s.project_id)
    if (sessionIdRef.current === s.id) {
      setSessionId(rest[0]?.id ?? null) // 删的是当前线:自动换剩余首条
    }
  }

  /** 行内改名提交:空值/未变视为取消;成功只改 sessionsMap 单条
   * (header 会话名/移动端下拉同源派生,不需要额外同步)。 */
  async function commitRename(s: ChatSession, raw: string) {
    setRenaming(null)
    const title = raw.trim().slice(0, 64)
    if (!title || title === s.title) return
    try {
      await patchSession(s.id, { title })
      setSessionsMap((prev) => ({
        ...prev,
        [s.project_id]: (prev[s.project_id] ?? []).map((x) =>
          x.id === s.id ? { ...x, title } : x
        ),
      }))
    } catch (e) {
      flashMsg(errText(e, "重命名失败"))
    }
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
          <div>
            <h2 className="text-xs font-medium text-muted-foreground">会话</h2>
            <p className="text-[10px] leading-tight text-muted-foreground/50">按项目分组</p>
          </div>
          <button
            onClick={() => void newSession()}
            disabled={projectId == null}
            className="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary disabled:opacity-40"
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
                        <div
                          key={s.id}
                          className={cn(
                            "group/ses flex w-full items-center gap-1 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors",
                            sessionId === s.id
                              ? "bg-primary/10 font-medium text-primary"
                              : "text-foreground/75 hover:bg-muted/60"
                          )}
                        >
                          {renaming === s.id ? (
                            <input
                              autoFocus
                              defaultValue={s.title}
                              maxLength={64}
                              className="min-w-0 flex-1 rounded border border-input bg-background px-1.5 py-0.5 text-[13px] outline-none focus:border-primary/50"
                              onBlur={(e) => void commitRename(s, e.target.value)}
                              onKeyDown={(e) => {
                                // 组合期放行:中文候选窗的 Enter 是上屏不是提交
                                if (e.nativeEvent.isComposing) return
                                if (e.key === "Enter") {
                                  e.preventDefault()
                                  void commitRename(s, e.currentTarget.value)
                                }
                                if (e.key === "Escape") setRenaming(null)
                              }}
                            />
                          ) : (
                            <>
                              <button
                                onClick={() => pickSession(s)}
                                title={s.cc_session_id ? `${s.cc_session_id}(双击复制)` : undefined}
                                onDoubleClick={() => s.cc_session_id && void copyAnchor(s.cc_session_id)}
                                className="flex min-w-0 flex-1 items-center gap-2"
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
                              <button
                                title="重命名"
                                onClick={() => setRenaming(s.id)}
                                className="hidden shrink-0 rounded p-0.5 text-muted-foreground/50 transition-colors hover:bg-muted hover:text-foreground group-hover/ses:block"
                              >
                                <Pencil className="size-3.5" strokeWidth={1.75} />
                              </button>
                              <button
                                title="删除会话"
                                onClick={() => void removeSession(s)}
                                className="hidden shrink-0 rounded p-0.5 text-muted-foreground/50 transition-colors hover:bg-destructive/10 hover:text-destructive group-hover/ses:block"
                              >
                                <Trash2 className="size-3.5" strokeWidth={1.75} />
                              </button>
                            </>
                          )}
                        </div>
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
        {/* 面包屑:项目 / 会话(层级一眼可辨);口号降级为 title */}
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm">
              <span className="text-muted-foreground/70">{project?.name ?? "…"}</span>
              <span className="mx-1.5 text-muted-foreground/40">/</span>
              <span className="font-medium">{session?.title || "新对话"}</span>
            </div>
            {session?.cc_session_id && (
              <>
                <span
                  className={
                    "inline-block size-1.5 shrink-0 rounded-full " +
                    (ccLink?.alive ? "bg-primary" : "bg-muted-foreground/30")
                  }
                  title={ccLink?.alive
                    ? `CC 长链接:保持中${ccLink.busy ? "(处理中)" : `,空闲 ${ccLink.idle_sec}s`}`
                    : "CC 长链接:已回收,下条消息冷启动重起"}
                />
                <span
                  className="hidden cursor-copy font-mono text-[10px] text-muted-foreground/70 sm:inline"
                  title={`${session.cc_session_id}(双击复制)`}
                  onDoubleClick={() => void copyAnchor(session.cc_session_id!)}
                >
                  {copiedAnchor === session.cc_session_id ? "✓ 已复制" : session.cc_session_id.slice(0, 8)}
                </span>
              </>
            )}
          </div>
          {/* 模型入口统一收进输入框右下角(⚡当前档 ▾);此处只留文件面板钮 */}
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
        {/* 移动端第二行:项目/会话下拉收一行(模型入口在输入框右下角),字号小、不折行 */}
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
        </div>
      </header>

      <div
        ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget
          nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120
          if (nearBottomRef.current) setHasNew(false)
          // feed 流:触顶自动加载更早(iOS 橡皮筋拉动同样触发)
          if (el.scrollTop < 60 && !loadingRef.current && !busy) {
            if (histMode === "turns" && turnsMore.more) {
              void loadEarlierTurns()
            } else if (histMode === "legacy" && turns.length >= histLimit) {
              loadingRef.current = true
              setLoadingEarlier(true)
              setHistLimit((l) => l + 60) // legacy:重拉更大窗口,数据回来关 loading
            }
          }
        }}
        className="min-h-0 min-w-0 flex-1 overflow-y-auto py-5"
      >
        {/* 消息列限宽居中:长文档最佳行宽;移动端自然全宽 */}
        <div className="mx-auto w-full max-w-3xl space-y-6 px-1 pb-1 sm:px-2">
        {/* feed 流:按钮退役,触顶自动加载;这里只留进行中指示 */}
        {loadingEarlier && (
          <div className="mx-auto flex items-center gap-1.5 py-1 text-[11px] text-muted-foreground">
            <span className="size-1.5 animate-pulse rounded-full bg-primary" /> 加载更早…
          </div>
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
          <MTurnBubble
            key={t.turnNo != null ? `${t.role[0]}${t.turnNo}` : i}
            turn={t}
            projectId={project?.id}
            onPlanAction={planAction}
            onRewind={rewindTo}
          />
        ))}
        {busy && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="inline-flex shrink-0 gap-1">
              <Dot delay="0ms" />
              <Dot delay="160ms" />
              <Dot delay="320ms" />
            </span>
            <span className="shrink-0">执行中</span>
            <span className="shrink-0 tabular-nums">{busySec}s</span>
            {imBusy && imTask ? (
              <span className="hidden truncate text-muted-foreground/60 sm:inline">
                (微信任务:{imTask})
              </span>
            ) : (
              <span className="hidden truncate text-muted-foreground/60 sm:inline">
                (长任务可能需要几分钟)
              </span>
            )}
          </div>
        )}
        {/* AI 向你决策的卡(计划审批/提问/放行)嵌在消息流里:
            它本就是对话的一环——AI 问→你答;空队列不出场 */}
        <ApprovalCard />
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <DispatchCopy />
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
        {pending.length > 0 && (
          <div className="mb-1.5 flex animate-pop items-center gap-1.5 overflow-x-auto">
            {/* 附件 chips:待发送列表,随消息发送;模型入口已挪进输入框右下角 */}
            {pending.map((f) => (
              <span key={`${f.name}:${f.size}`} className="flex shrink-0 items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                {/\.png|\.jpe?g|\.gif|\.webp|\.bmp$/i.test(f.name) ? "🖼" : f.name.endsWith(".txt") ? "📄" : "📎"} {f.name}
                <button className="opacity-60 hover:opacity-100" onClick={() => setPending((p) => p.filter((x) => x !== f))}>×</button>
              </span>
            ))}
          </div>
        )}
        {/* 输入卡片分两层(学 Claude app):层1 textarea 独占整行,层2 工具条左右分区 */}
        <div
          className={
            "relative rounded-2xl border bg-card p-1.5 pl-2 focus-within:border-primary/50 transition-colors " +
            (planMode ? "border-amber-500/60" : "border-input")}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            stageFromDataTransfer(e.dataTransfer)
          }}
        >
        <div className="flex items-end gap-1">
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
          <textarea
            ref={inputRef}
            className="max-h-40 min-h-9 flex-1 resize-none bg-transparent px-1 py-2 text-[15px] outline-none lg:max-h-72 lg:min-h-24"
            placeholder={planMode ? "Plan 模式:描述任务,先出方案,批准后执行…" : "给数字员工派个活"}
            rows={1}
            value={input}
            onChange={(e) => {
              setInput(e.target.value)
              setCmdClosed(false)
            }}
            onPaste={(e) => {
              // 文件(截图/复制的文件)→ 暂存 chips;纯文本不拦截,默认进输入框
              const { files } = clipboardFiles(e.clipboardData)
              if (files.length) {
                e.preventDefault()
                stageFromDataTransfer(e.clipboardData)
              }
            }}
            onKeyDown={(e) => {
              // 输入法组合期一律放行:组合中 Enter 是上屏不是发送,
              // 方向键要留给候选窗翻页(手机+中文主场景)
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              if (e.key === "Tab" && e.shiftKey) {
                e.preventDefault() // Shift+Tab:对话/Plan 模式切换(CC 原生同款)
                setPlanMode((v) => !v)
                return
              }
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
        </div>
        <div className="flex items-center gap-1 pt-0.5">
          {/* 指令面板入口:收进工具条(不再独占正文列);键盘党直接打 /  */}
          <button
            title="指令面板(/)"
            onClick={() => {
              setInput((v) => (v.startsWith("/") ? v : "/" + v))
              setCmdClosed(false)
            }}
            className="flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-primary"
          >
            <SquareSlash className="size-4" strokeWidth={1.75} />
          </button>
          {/* 模式徽标(CC 原生 Shift+Tab 同款):点击或 Shift+Tab 切换;
              Plan 工作流进行中(待批/执行)也亮起 */}
          <button
            type="button"
            title={planOn ? "Plan 模式:先出方案,批准后全权限执行(Shift+Tab 切换)" : "普通对话模式(Shift+Tab 切到 Plan)"}
            onClick={() => setPlanMode((v) => !v)}
            className={
              "flex h-7 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] font-medium transition-colors " +
              (planMode
                ? "bg-amber-500/20 text-amber-600 ring-1 ring-amber-500/40 dark:text-amber-400"
                : planActive
                  ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                  : "text-muted-foreground/70 hover:text-foreground")
            }
          >
            {planOn ? "📋 Plan" : "💬 对话"}
          </button>
          {/* 模型切换(学 Claude app「⚡快速 ▾」):图标+当前档名,点开向上弹菜单 */}
          <div ref={modelMenuRef} className="relative shrink-0">
            {modelMenu && (
              <div className="absolute bottom-full left-0 z-10 mb-2 w-48 rounded-lg border border-border bg-card py-1 shadow-lg">
                <button
                  className={cn(
                    "flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted",
                    !session?.model_alias && "font-medium text-primary"
                  )}
                  onClick={() => {
                    void changeModel("")
                    setModelMenu(false)
                  }}
                >
                  <span className="flex-1">默认模型</span>
                  <span className="text-[10px] text-muted-foreground">跟随项目</span>
                  {!session?.model_alias && <CheckCircle2 className="size-3.5" />}
                </button>
                {enabledModels.map((m) => (
                  <button
                    key={m.id}
                    className={cn(
                      "flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted",
                      session?.model_alias === m.alias && "font-medium text-primary"
                    )}
                    onClick={() => {
                      void changeModel(m.alias)
                      setModelMenu(false)
                    }}
                  >
                    <span className="flex-1">{m.alias}</span>
                    {session?.model_alias === m.alias && <CheckCircle2 className="size-3.5" />}
                  </button>
                ))}
              </div>
            )}
            <button
              title={session?.model_alias ? `模型:${session.model_alias}` : "切换会话模型"}
              aria-label="会话模型"
              disabled={!session}
              onFocus={refreshModels}
              onClick={() => {
                refreshModels()
                setModelMenu((v) => !v)
              }}
              className="flex h-9 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
            >
              <Zap className="size-3.5" strokeWidth={1.75} />
              <span className="max-w-28 truncate">{session?.model_alias || "默认模型"}</span>
              <ChevronDown className="size-3" strokeWidth={2} />
            </button>
          </div>
          {ctxUsage && ctxUsage.requests > 0 && (() => {
            const cachePct = Math.round(
              (ctxUsage.cache_read /
                Math.max(
                  ctxUsage.input_tokens + ctxUsage.output_tokens + ctxUsage.cache_read,
                  1
                )) * 100
            )
            // 构成(估算口径):历史消息 / 系统与工具(含技能包、MCP)
            const hist = ctxUsage.history_tokens ?? 0
            const fixed = ctxUsage.fixed_tokens ?? 0
            const histPct = Math.round((hist / Math.max(hist + fixed, 1)) * 100)
            return (
              <div ref={ctxMenuRef} className="relative shrink-0">
                {ctxMenu && (
                  <div className="absolute bottom-full left-0 z-10 mb-2 w-64 rounded-lg border border-border bg-card py-2 shadow-lg">
                    <div className="px-3">
                      <span className="block text-base font-semibold tabular-nums text-foreground">
                        {ctxUsage.context_tokens.toLocaleString()}
                        <span className="ml-1 text-[11px] font-normal text-muted-foreground">
                          tokens 上下文
                        </span>
                      </span>
                      <span className="mt-0.5 block font-mono text-[10px] text-muted-foreground">
                        {ctxUsage.model || "—"}
                      </span>
                    </div>
                    <span className="my-1.5 block border-t border-border" />
                    <div className="px-3">
                      <p className="mb-1 text-[10px] font-medium text-muted-foreground">
                        构成(估算)
                      </p>
                      <div className="flex h-1.5 overflow-hidden rounded-full bg-muted">
                        <span
                          className="block h-full bg-primary/80"
                          style={{ width: `${histPct}%` }}
                        />
                        <span
                          className="block h-full bg-muted-foreground/40"
                          style={{ width: `${100 - histPct}%` }}
                        />
                      </div>
                      <div className="mt-1.5 space-y-0.5 text-[11px]">
                        <span className="flex justify-between">
                          <span className="flex items-center gap-1 text-muted-foreground">
                            <span className="size-1.5 rounded-full bg-primary/80" />
                            历史消息
                          </span>
                          <span className="tabular-nums">{fmtTokens(hist)}({histPct}%)</span>
                        </span>
                        <span className="flex justify-between">
                          <span className="flex items-center gap-1 text-muted-foreground">
                            <span className="size-1.5 rounded-full bg-muted-foreground/40" />
                            系统与工具
                          </span>
                          <span className="tabular-nums">{fmtTokens(fixed)}({100 - histPct}%)</span>
                        </span>
                      </div>
                    </div>
                    {ctxUsage.breakdown && ctxUsage.breakdown.length > 0 && (
                      <div className="mt-1.5 border-t border-border px-3 pt-1.5">
                        <p className="mb-1 text-[10px] font-medium text-muted-foreground">
                          最大的轮次
                        </p>
                        {ctxUsage.breakdown.map((b, i) => (
                          <span key={i} className="flex items-baseline justify-between gap-2 text-[11px]">
                            <span className="min-w-0 flex-1 truncate text-muted-foreground">
                              {b.label || "(空)"}
                            </span>
                            <span className="shrink-0 tabular-nums">{fmtTokens(b.tokens)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="mt-1.5 border-t border-border px-3 pt-1.5">
                      <span className="flex justify-between text-[11px]">
                        <span className="text-muted-foreground">本会话请求</span>
                        <span className="tabular-nums">{ctxUsage.requests} 次</span>
                      </span>
                      <span className="flex justify-between text-[11px]">
                        <span className="text-muted-foreground">输入 / 输出</span>
                        <span className="tabular-nums">
                          {fmtTokens(ctxUsage.input_tokens)} / {fmtTokens(ctxUsage.output_tokens)}
                        </span>
                      </span>
                      <span className="mt-1 flex justify-between text-[10px] text-muted-foreground">
                        <span>缓存命中</span>
                        <span className="tabular-nums">{cachePct}%</span>
                      </span>
                    </div>
                  </div>
                )}
                <button
                  title="上下文构成"
                  aria-label="上下文构成"
                  onClick={() => setCtxMenu((v) => !v)}
                  className="flex h-9 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] tabular-nums text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <Gauge className="size-3.5" strokeWidth={1.75} />
                  {fmtTokens(ctxUsage.context_tokens)}
                  <ChevronDown className="size-3" strokeWidth={2} />
                </button>
              </div>
            )
          })()}
          <span className="ml-auto" />
          {/* + 上传:附件进项目 uploads/,chips 显示、随消息发送 */}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              stageFiles(e.target.files)
              e.target.value = ""
            }}
          />
          <button
            title="上传附件"
            onClick={() => fileInputRef.current?.click()}
            className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Plus className="size-4.5 lg:size-4" strokeWidth={2.25} />
          </button>
          {busy && (
            <button
              title="强制停止任务"
              onClick={() => void killRunning()}
              className="flex size-10 shrink-0 items-center justify-center rounded-full border border-destructive/50 text-destructive transition-colors hover:bg-destructive hover:text-destructive-foreground active:scale-95 lg:size-9"
            >
              <Square className="size-3.5 fill-current" />
            </button>
          )}
          <button
            title={busy ? "发送(排队执行)" : "发送"}
            className={cn(
              // 圆形发送钮:手机 44px 触控,桌面 36px;进行中仍可发送(排队)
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
        </div>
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
/** localStorage 数字读回:缺失/脏值一律 null(持久过期让兜底逻辑接管)。 */
function numberOrNull(v: string | null): number | null {
  const n = Number(v)
  return v != null && v !== "" && Number.isInteger(n) ? n : null
}

function turnsFromBlocks(blocks: TurnBlock[]): Turn[] {
  const out: Turn[] = []
  for (const b of blocks) {
    if (b.prompt)
      out.push({ role: "user", text: b.prompt, turnNo: b.turn_no,
                 attachments: b.attachments?.length ? b.attachments : undefined })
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

/** 段:一个轮次(user? + assistant),按 assistant.turnNo 对齐。
 *  合并/接管协议(引用稳定、乐观保护、plan 重挂)在 lib/turns.ts,带单测。 */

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
/** 战役卡片(ADR-003 一期):workflow 轮的编排可视化。
 *
 * 数据源是 watcher 落的 turn_event steps:tool_use(tool=agent,payload 带
 * {phase,label})= 代理启动;tool_result(text 以 "label:" 开头)= 该代理
 * 完成。payload 是我们自己写的结构化 JSON(非 CC 格式,防腐层产物)。
 */
function WorkflowSteps({ steps, live }: { steps: TurnStep[]; live?: boolean }) {
  const agents = steps.filter((s) => s.tool === "agent")
  const results = steps.filter((s) => s.kind === "tool_result" && s.text)
  // 配对键:agentId(watcher 落的 payload;result 侧是 journal 原文的 agentId)
  const agentIdOf = (s: TurnStep): string => {
    try {
      const p = JSON.parse(s.payload || "{}")
      return String(p.agent_id ?? p.agentId ?? "")
    } catch {
      return ""
    }
  }
  const resultOf = (a: TurnStep) =>
    results.find((r) => agentIdOf(r) && agentIdOf(r) === agentIdOf(a))
  const phaseOf = (s: TurnStep): string => {
    try {
      return JSON.parse(s.payload || "{}").phase || ""
    } catch {
      return ""
    }
  }
  const phases = [...new Set(agents.map(phaseOf).filter(Boolean))]
  const doneCount = agents.filter((a) => resultOf(a)).length
  const running = !!live && doneCount < agents.length
  return (
    <div className="mb-1.5 overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center gap-2 border-b border-border bg-muted/40 px-3 py-1.5 text-[11px] text-muted-foreground">
        <Gauge className="size-3.5 text-primary/70" />
        Workflow · {agents.length} 个代理
        <span className="tabular-nums">
          {doneCount}/{agents.length}
        </span>
        {running && <span className="size-1.5 animate-pulse rounded-full bg-primary" />}
      </div>
      <div className="divide-y divide-border/60">
        {(phases.length ? phases : [""]).map((ph) => (
          <div key={ph} className="px-3 py-1.5">
            {ph && <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground/70">{ph}</div>}
            <ul className="space-y-1">
              {agents.filter((a) => phaseOf(a) === ph).map((a) => {
                const done = !!resultOf(a)
                const res = resultOf(a)
                return (
                  <li key={a.seq} className="text-xs">
                    <div className="flex items-center gap-1.5">
                      {done ? (
                        <CheckCircle2 className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                      ) : running ? (
                        <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" />
                      ) : (
                        <span className="size-1.5 shrink-0 rounded-full bg-muted-foreground/40" title="未见完成事件" />
                      )}
                      <span className={cn("truncate", done ? "text-foreground/80" : "text-foreground")}>
                        {a.text.replace(/^\[[^\]]*\]\s*/, "")}
                      </span>
                    </div>
                    {res && (
                      <div className="mt-0.5 truncate pl-5 text-[11px] text-muted-foreground" title={res.text}>
                        {res.text.slice(0, 90)}
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </div>
    </div>
  )
}

function StepsDisclosure({ steps, duration, live }: {
  steps: TurnStep[]; duration?: number; live?: boolean
}) {
  const [open, setOpen] = useState(!!live)
  useEffect(() => {
    if (live) setOpen(true) // 执行中实时展开:AI 干活的过程直接铺在人消息下面
  }, [live])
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
/** Markdown 渲染纪律:远程图片不自动加载——CC 回复可被注入内容影响,
 * ![](https://…) 的自动请求会泄露管理员 IP/阅读时点。 */
const mdNoRemoteImages = {
  img: ({ alt }: { alt?: string }) => (
    <span className="mx-0.5 rounded bg-muted px-1 py-0.5 text-[11px] text-muted-foreground">
      🖼 {alt || "图片"}(未自动加载)
    </span>
  ),
}

function TurnBubble({
  turn,
  projectId,
  onPlanAction,
  onRewind,
}: {
  turn: Turn
  projectId?: number
  onPlanAction: (pid: number, action: "approve" | "cancel") => Promise<void>
  onRewind: (turnNo: number, text: string) => Promise<void>
}) {
  const user = turn.role === "user"
  const at = turn.at ? new Date(turn.at) : null
  const [copied, setCopied] = useState(false)
  // 长按/右键菜单(微信语感):手机 pointerdown 起 500ms,桌面 contextmenu;
  // 锚定气泡下方,不遮目标行。点外关闭用 pointerdown——触屏松手后浏览器
  // 合成的兼容 mousedown 会立刻误关(mousedown 同款模式在触摸端有此坑)。
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const pressTimer = useRef(0)
  const pressOrigin = useRef<{ x: number; y: number } | null>(null)
  useEffect(() => {
    if (!menuOpen) return
    const close = (e: PointerEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false)
    }
    document.addEventListener("pointerdown", close)
    return () => document.removeEventListener("pointerdown", close)
  }, [menuOpen])
  useEffect(() => () => window.clearTimeout(pressTimer.current), [])
  function cancelPress() {
    window.clearTimeout(pressTimer.current)
    pressOrigin.current = null
  }
  function onBubblePointerDown(e: ReactPointerEvent) {
    if (e.pointerType === "mouse") return // 桌面走右键,不抢按下
    pressOrigin.current = { x: e.clientX, y: e.clientY }
    window.clearTimeout(pressTimer.current)
    pressTimer.current = window.setTimeout(() => setMenuOpen(true), 500)
  }
  function onBubblePointerMove(e: ReactPointerEvent) {
    const o = pressOrigin.current
    if (!o) return
    const dx = e.clientX - o.x
    const dy = e.clientY - o.y
    if (dx * dx + dy * dy > 100) cancelPress() // 移动>10px:是滚动不是长按
  }
  async function doRewind() {
    setMenuOpen(false)
    if (turn.turnNo == null) return
    if (!window.confirm("回滚到这条消息之前?之后的对话将移除,CC 将失忆(有自动备份)")) return
    await onRewind(turn.turnNo, turn.text)
  }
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
      <div className="relative flex flex-col items-end">
        {/* 消息还原保真:附件条在上(先发图)、文字气泡在下(后打字),
            气泡文本剥注入段——只显示用户当时说的话(数据不动,仅渲染层) */}
        <AttachRow prompt={turn.text} attachments={turn.attachments} />
        <p
          className="max-w-[85%] select-none whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-[15px] leading-relaxed text-primary-foreground"
          title={at ? at.toLocaleString("zh-CN", { hour12: false }) : undefined}
          onPointerDown={onBubblePointerDown}
          onPointerMove={onBubblePointerMove}
          onPointerUp={cancelPress}
          onPointerCancel={cancelPress}
          onContextMenu={(e) => {
            e.preventDefault()
            cancelPress()
            setMenuOpen(true)
          }}
        >
          {stripAttachInjection(turn.text)}
        </p>
        {menuOpen && (
          <div
            ref={menuRef}
            className="absolute top-full right-0 z-20 mt-1 w-40 rounded-lg border border-border bg-card py-1 shadow-lg"
          >
            {turn.turnNo != null && (
              <button
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted"
                onClick={() => void doRewind()}
              >
                ⟲ 回滚到此刻
              </button>
            )}
            <button
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted"
              onClick={() => {
                setMenuOpen(false)
                void copyText(turn.text, setCopied)
              }}
            >
              {copied ? "已复制" : "复制文本"}
            </button>
          </div>
        )}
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
        {!turn.plan && !turn.executing && (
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
      {turn.steps && turn.steps.some((s) => s.tool === "agent") ? (
        <WorkflowSteps steps={turn.steps} live={turn.executing} />
      ) : (
        turn.steps && (
          <StepsDisclosure steps={turn.steps} duration={turn.duration} live={turn.executing} />
        )
      )}
      {turn.plan ? (
        <PlanCard
          plan={turn.plan}
          projectId={projectId}
          onApprove={() => void onPlanAction(turn.plan!.id, "approve")}
          onCancel={() => void onPlanAction(turn.plan!.id, "cancel")}
        />
      ) : turn.executing && !turn.text ? (
        /* 进行中:typing 点(步骤在上方实时展开,这里只做活性指示) */
        <div className="flex items-center gap-1 py-1" aria-label="执行中">
          <span className="size-1.5 animate-pulse rounded-full bg-primary/70" />
          <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:150ms]" />
          <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:300ms]" />
        </div>
      ) : (
        <div className="text-[15px] leading-relaxed [&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs [&_code]:break-all [&_code]:font-mono [&_code]:text-[13px] [&_a]:break-all [&_a]:text-primary [&_a]:underline [&_p]:my-2 [&_p]:break-words [&_li]:break-words [&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:mt-4 [&_h1]:text-lg [&_h2]:mt-4 [&_h2]:font-semibold [&_h3]:mt-3 [&_h3]:font-medium [&_table]:my-2.5 [&_table]:block [&_table]:overflow-x-auto [&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground">
          <Markdown components={mdNoRemoteImages}>{turn.text}</Markdown>
        </div>
      )}
    </div>
  )
}

/** 剪贴板兜底:http+IP 访问无 navigator.clipboard(仅 secure context),
 * 老路 textarea+execCommand 照样能复制。 */
async function copyText(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text)
    return
  }
  const ta = document.createElement("textarea")
  ta.value = text
  ta.style.position = "fixed"
  ta.style.opacity = "0"
  document.body.appendChild(ta)
  ta.select()
  try {
    if (!document.execCommand("copy")) throw new Error("复制失败(浏览器拦截)")
  } finally {
    ta.remove()
  }
}

/** 「复制最近 CC 调度全貌」:一键拿 argv/env(脱敏)/prompt/cwd 全文,
 * 排障时贴给谁都能复现 CLI 是怎么被调的。常驻消息流尾,低亮度不扰。 */
function DispatchCopy() {
  const [msg, setMsg] = useState("")
  const copy = async () => {
    try {
      const res = await fetch("api/cc-dispatch", {
        headers: { "X-Admin-Key": getKey() },
      })
      if (res.status === 401) throw new NeedKeyError()
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const { dispatch } = (await res.json()) as { dispatch: Record<string, unknown> | null }
      if (!dispatch) {
        setMsg("还没有调度记录")
        return
      }
      // 原样 JSON 直出:不拼格式,复制的就是调度的全部内容
      await copyText(JSON.stringify(dispatch, null, 2))
      setMsg("已复制 ✓")
    } catch (e) {
      setMsg(e instanceof Error && e.message ? e.message : "复制失败")
    }
    window.setTimeout(() => setMsg(""), 2500)
  }
  return (
    <div className="flex items-center justify-center gap-2 pt-1 text-[10px] text-muted-foreground/50">
      <button className="transition-colors hover:text-foreground" onClick={() => void copy()}>
        ⧉ 复制最近 CC 调度全貌
      </button>
      {msg && <span>{msg}</span>}
    </div>
  )
}

/** 方案卡片:/plan 的产出——方案正文 + 按钮审批,执行结果随轮询追加。 */
const res404 = (r: Response) => r.status === 404

function PlanCard({
  plan,
  projectId,
  onApprove,
  onCancel,
}: {
  plan: PlanItem
  projectId?: number
  onApprove: () => void
  onCancel: () => void
}) {
  const [viewer, setViewer] = useState(false)
  // 计划文件直链:项目计划目录最新 md(CC 落盘的事实产物),点开即读
  const [fileViewer, setFileViewer] = useState<{ name: string; body: string } | null>(null)
  const [fileMsg, setFileMsg] = useState("")
  const openPlanFile = async () => {
    if (!projectId) return
    setFileMsg("")
    try {
      const r = await fetch(`api/projects/${projectId}/latest-plan`, {
        headers: { "X-Admin-Key": getKey() },
      })
      if (res404(r)) {
        setFileMsg("暂无计划文件")
        return
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const { path } = (await r.json()) as { path: string }
      const f = await fetchFile(projectId, path)
      setFileViewer({ name: path.split("/").pop() || path, body: f.content })
    } catch (e) {
      setFileMsg(e instanceof Error ? e.message : "打开失败")
    }
  }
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
      <div className={cn("mb-2 flex items-center gap-2 text-[11px] font-medium", m.tone)}>
        {m.text}
        <button
          className="ml-auto rounded p-0.5 text-muted-foreground/60 transition-colors hover:text-foreground"
          title="全屏查看(方案+执行结果)"
          onClick={() => setViewer(true)}
        >
          <Maximize2 className="size-3.5" strokeWidth={1.75} />
        </button>
        {projectId && (
          <button
            className="rounded p-0.5 text-muted-foreground/60 transition-colors hover:text-primary"
            title="打开项目里的计划文件(md)"
            onClick={() => void openPlanFile()}
          >
            <FileText className="size-3.5" strokeWidth={1.75} />
          </button>
        )}
        {fileMsg && <span className="text-[10px] text-muted-foreground/70">{fileMsg}</span>}
      </div>
      <Markdown components={mdNoRemoteImages}>{plan.plan_text}</Markdown>
      {plan.status === "running" && (
        <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
          CC 正在后台调研与执行,过程步骤随事件流上屏;需要你决策时下方会出现
          <span className="mx-0.5 text-amber-600 dark:text-amber-400">审批卡</span>
          ——110 秒无人应答会自动拒绝,记得盯一下。
        </p>
      )}
      {viewer && (
        <DocViewer
          title={`方案 · ${m.text.replace(/^[^\w\u4e00-\u9fff]+/, "")}`}
          body={plan.plan_text + (plan.result ? "\n\n---\n\n## 执行结果\n\n" + plan.result : "")}
          onClose={() => setViewer(false)}
        />
      )}
      {fileViewer && (
        <DocViewer
          title={`📄 ${fileViewer.name}`}
          body={fileViewer.body}
          onClose={() => setFileViewer(null)}
        />
      )}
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
          <Markdown components={mdNoRemoteImages}>{plan.result}</Markdown>
        </div>
      )}
    </div>
  )
}

/** 附件行(ADR-009):轮文本提取附件路径,图片缩略图(本地优先 fetch blob,
 *  失败 🧩 缺省),文件 chip 点击取回打开。 */
function AttachRow({ prompt, attachments }: {
  prompt: string; attachments?: string[]
}) {
  // 结构化字段优先(ADR-009);旧轮兜底:微信链注入文本提取
  const { images, files } = useMemo(
    () => (attachments?.length
      ? (() => {
          const IMG = /\.(png|jpe?g|gif|webp|bmp)$/i
          return {
            images: attachments.filter((x) => IMG.test(x)),
            files: attachments.filter((x) => !IMG.test(x)),
          }
        })()
      : extractAttach(prompt)),
    [prompt, attachments],
  )
  if (!images.length && !files.length) return null
  return (
    <div className="mt-1.5 flex animate-pop flex-wrap justify-end gap-1.5">
      {images.map((pt) => <AttachThumb key={pt} path={pt} />)}
      {files.map((pt) => <AttachFile key={pt} path={pt} />)}
    </div>
  )
}

function useAssetBlob(path: string): { url: string | null; source: string; miss: boolean } {
  const [url, setUrl] = useState<string | null>(null)
  const [source, setSource] = useState("")
  const [miss, setMiss] = useState(false)
  useEffect(() => {
    let alive = true
    fetch(`api/asset?path=${encodeURIComponent(path)}`, {
      headers: { "X-Admin-Key": getKey() },
    })
      .then((r) =>
        r.ok ? r.blob().then((b) => ({ b, src: r.headers.get("X-Attach-Source") || "" }))
             : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(({ b, src }) => {
        if (!alive) return
        setUrl(URL.createObjectURL(b))
        setSource(src)
      })
      .catch(() => alive && setMiss(true))
    return () => {
      alive = false
    }
  }, [path])
  return { url, source, miss }
}

/** 全屏预览层(原型同款):大图 + 来源标注 + 点击遮罩关闭。 */
function AttachOverlay({ url, source, onClose }: {
  url: string; source: string; onClose: () => void
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-black/85 p-6"
      onClick={onClose}
    >
      <img src={url} alt="" className="max-h-[76vh] max-w-[88vw] rounded-xl shadow-2xl" />
      <p className="mt-4 text-xs text-muted-foreground">
        来源:
        {source === "oss" ? (
          <span className="ml-1 text-amber-500">☁ OSS 回源(30 天内可看)</span>
        ) : (
          <span className="ml-1 text-emerald-500">本地文件 · 零 OSS 流量</span>
        )}
      </p>
      <button className="absolute top-4 right-5 text-2xl text-muted-foreground/80" onClick={onClose}>
        ×
      </button>
    </div>
  )
}

function AttachThumb({ path }: { path: string }) {
  const { url, source, miss } = useAssetBlob(path)
  const [zoom, setZoom] = useState(false)
  if (miss)
    return (
      <div className="flex size-24 animate-pop flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-border text-[10px] text-muted-foreground/70">
        🧩 已过期
      </div>
    )
  if (!url) return <div className="size-24 animate-pulse rounded-xl bg-muted/60" />
  return (
    <>
      <div className="relative size-24">
        <img
          src={url}
          alt=""
          title="点击查看大图"
          className="size-24 cursor-zoom-in rounded-xl border border-border object-cover transition-colors hover:border-primary/50"
          onClick={() => setZoom(true)}
        />
        <span
          className={
            "absolute right-1 bottom-1 rounded-full px-1.5 py-px text-[9px] text-white " +
            (source === "oss" ? "bg-amber-500/90" : "bg-black/60")
          }
        >
          {source === "oss" ? "☁ OSS" : "本地"}
        </span>
      </div>
      {zoom && (
        <AttachOverlay url={url} source={source} onClose={() => setZoom(false)} />
      )}
    </>
  )
}

function AttachFile({ path }: { path: string }) {
  const { url, miss } = useAssetBlob(path)
  const name = path.split("/").pop() || path
  if (miss)
    return (
      <span className="flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-[11px] text-muted-foreground/50">
        🧩 {name}(已过期)
      </span>
    )
  return (
    <button
      title="点击打开/下载"
      disabled={!url}
      onClick={() => url && window.open(url, "_blank")}
      className="flex items-center gap-1 rounded-full bg-black/15 px-2.5 py-1 text-[11px] transition-colors hover:bg-black/25 disabled:opacity-60"
    >
      📎 {name}
    </button>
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
