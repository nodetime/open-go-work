/** 对话页逻辑中枢(desktop/mobile 双版本共用,从 ChatPage 全量抽出):
 *  会话/轮次加载与 5s 轮询、busy 派生、im-busy、planMode、发送/方案流、
 *  附件暂存与上传、指令面板、模型切换、锚定 adopt……两版 UI 只做渲染,
 *  禁止复制逻辑。 */
import { onHubChange } from "@/hooks/useHubSocket"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import type {
  ChangeEvent as ReactChangeEvent,
  ClipboardEvent as ReactClipboardEvent,
  KeyboardEvent as ReactKeyboardEvent,
  UIEvent as ReactUIEvent,
} from "react"
import { readRememberedHeight, RESIZE_BASE_KEY } from "@/lib/inputResize"
import { getKey, NeedKeyError } from "@/lib/api"
import { fetchModels, type ModelEntryItem } from "@/lib/modelsApi"
import {
  createSession,
  deleteSession,
  fetchCcLink,
  fetchPendingPlan,
  fetchSessionHistory,
  fetchSessionTurns,
  fetchSessions,
  patchSession,
  resumeQueue as resumeQueueApi,
  rewindSession,
  sendChat,
  type CcLink,
  type ChatSendResult,
  type ChatSession,
  type TurnsResponse,
} from "@/lib/sessionsApi"
import {
  POLL_FAST_MS,
  POLL_SLOW_MS,
  createChatSocket,
} from "@/lib/chatSocket"
import type { Project } from "@/lib/projectsApi"
import {
  fetchFile,
  fetchFileGrep,
  fetchFileSearch,
  fetchFiles,
  mkdir,
  removeEntry,
  saveFile,
  uploadFile,
} from "@/lib/filesApi"
import { fetchUsageContext, type UsageContext } from "@/lib/usageApi"
import { fetchCommands, type CommandItem } from "@/lib/commandsApi"
import {
  approvePlan,
  cancelPlan,
  createPlan,
  getPlan,
  type PlanItem,
} from "@/lib/plansApi"
import {
  adoptServerTurns,
  freshEarlier,
  maxUserTurnNo,
  needsWiderWindow,
  ownTurnNo,
  prependEarlier,
  turnsFromBlocks,
  type Turn,
} from "@/lib/turns"
import { modelOptions, projectLock } from "@/lib/machines"
import { pickImTask, type ImTask } from "@/lib/imTask"
import { clipboardFiles } from "@/lib/clipboard"
import { serializeQuotes, type FileQuote } from "@/lib/quote"

export function useChat({
  projects,
  routeProjectId,
  routeSessionCc,
  syncRoute,
}: {
  projects: Project[]
  /** URL 解析的项目参数(/chat/:pid),未带为 null。 */
  routeProjectId: number | null
  /** URL 解析的会话参数(/chat/:pid/s/:sid),未带为 null。 */
  routeSessionCc: string | null
  /** 选中项回写 URL(App 注入,replace 不刷历史;非 chat 视图时自动跳过)。 */
  syncRoute: (pid: number | null, cc: string | null) => void
}) {
  // 项目/会话跟视图(open-go-work.view)同款持久:刷新/重进不回默认,停在原地
  const [projectId, setProjectId] = useState<number | null>(() =>
    numberOrNull(localStorage.getItem("open-go-work.chatProject")))
  const [sessionId, setSessionId] = useState<number | null>(() =>
    numberOrNull(localStorage.getItem("open-go-work.chatSession")))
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
  const [imTask, setImTask] = useState<ImTask | null>(null)
  useEffect(() => {
    let alive = true
    const tick = () =>
      fetch("/api/im-busy", { headers: { "X-Admin-Key": getKey() } })
        .then((r) => (r.ok ? r.json() : null))
        .then((d: { busy?: boolean; running?: { text?: string; channel?: string }[] } | null) => {
          if (!alive || !d) return
          imBusyRef.current = !!d.busy
          setImBusy(!!d.busy)
          setImTask(pickImTask(d.running as ImTask[] | undefined))
        })
        .catch(() => {})
    tick()
    // 2026-12-11 网络 20 倍:/ws/hub 指纹(im 在途)变化即推,这里收到
    // 立即拉——轮询退位 60s 对账兜底(隐藏仍整跳)
    const t = setInterval(() => {
      if (!document.hidden) tick()
    }, 60000)
    const offHub = onHubChange(tick)
    return () => {
      alive = false
      clearInterval(t)
      offHub()
    }
  }, [])
  // CC 长链接状态(ADR-004 池的观察口):5s 心跳,切会话即换锚重拉。声明在 busy
  // 之前——池里在途/排队也算 busy:发送请求到点放手后(CHAT_POST_MAX_WAIT_MS),
  // 执行指示与停止钮靠它撑住,不再依赖那个 HTTP 请求挂着
  const [ccLink, setCcLink] = useState<CcLink | null>(null)
  const ccTickRef = useRef<(() => Promise<unknown>) | null>(null)
  // turns 的最新值(给定时回调读,不吃发送那一刻的闭包快照)
  const turnsRef = useRef<Turn[]>([])
  useEffect(() => {
    turnsRef.current = turns
  }, [turns])
  // busy = 本地请求在途 / 微信链路任务 / 方案执行中 / CC 池忙 / 有轮在跑或有轮排队
  const busy =
    inflight > 0 ||
    imBusy ||
    !!ccLink?.busy ||
    turns.some((t) => t.executing || t.queued) ||
    turns.some((t) => t.plan?.status === "running")
  // 翻历史不被拽走:仅当贴底(或自己刚发送)才自动跟随滚动
  const nearBottomRef = useRef(true)
  // 首屏贴底标记:每会话一次(值=已跳的 sessionId),详见首屏 effect 注释
  const initJumpRef = useRef<number | "none" | null>(null)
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
  // P1 失败闸门:error 终态后排队消息暂停自动喂入——会话头黄条 + 恢复按钮。
  // 内存态不产生事件(指纹不变),轮询即使 fp 相同也要刷新这一位
  const [queuePaused, setQueuePaused] = useState(false)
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
      return JSON.parse(localStorage.getItem("open-go-work.projCollapsed") ?? "{}")
    } catch {
      return {}
    }
  })
  const toggleProject = (pid: number) => {
    setCollapsed((prev) => {
      const next = { ...prev, [pid]: !prev[pid] }
      localStorage.setItem("open-go-work.projCollapsed", JSON.stringify(next))
      return next
    })
  }
  const [ctxUsage, setCtxUsage] = useState<UsageContext | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const sessionIdRef = useRef<number | null>(null)
  const projectIdRef = useRef<number | null>(null)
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
      ? localStorage.removeItem("open-go-work.chatProject")
      : localStorage.setItem("open-go-work.chatProject", String(projectId))
  }, [projectId])
  useEffect(() => {
    sessionId == null
      ? localStorage.removeItem("open-go-work.chatSession")
      : localStorage.setItem("open-go-work.chatSession", String(sessionId))
  }, [sessionId])

  // URL ↔ 选中会合(路由化):按「谁变了」判方向——URL 变(直开分享链/前进
  // 后退)采纳 URL 为初始选中;state 变(界面切换/兜底重选)replace 回写,
  // 地址栏始终有可复制的 /chat/:pid/s/:sid。单 effect 串行裁决,分居两个
  // effect 会同拍互搏(采纳与回写来回覆盖);双未变幂等跳过(StrictMode 重跑)
  const pendingCcRef = useRef<string | null>(null) // URL 带的 cc 待列表到位后解析成行 id
  const prevSyncRef = useRef<{
    urlPid: number | null; urlCc: string | null; pid: number | null; sid: number | null
  } | null>(null)
  useEffect(() => {
    const prev = prevSyncRef.current
    prevSyncRef.current = {
      urlPid: routeProjectId, urlCc: routeSessionCc, pid: projectId, sid: sessionId,
    }
    // 首拍视作 URL 驱动(prev 空哨兵):直开深链采纳 URL,裸 /chat 落 state
    const urlChanged =
      prev == null || prev.urlPid !== routeProjectId || prev.urlCc !== routeSessionCc
    const stateChanged = prev != null && (prev.pid !== projectId || prev.sid !== sessionId)
    if (urlChanged) {
      // URL 带参优先于 localStorage(深链/前进后退)
      if (routeProjectId != null) setProjectId((p) => (p === routeProjectId ? p : routeProjectId))
      if (routeSessionCc != null) {
        // cc 是公开标识(UUID):列表已在则即时解析;不在则挂起,由切项目
        // effect 拉列表后解析;解析不出(不属于该项目)兜底回选默认线
        const list = sessionsMap[routeProjectId ?? projectId ?? -1]
        const hit = list?.find((s) => s.cc_session_id === routeSessionCc)
        if (hit) {
          pendingCcRef.current = null
          setSessionId((s) => (s === hit.id ? s : hit.id))
        } else {
          pendingCcRef.current = routeSessionCc
        }
        return // URL 带参:URL 即真相
      }
      if (routeProjectId != null) return
      // URL 无参(/chat 裸路径):落 state,走下方回写补齐地址栏
    }
    // 幂等出口:双未变且 URL 会话段已齐才早退;列表后到(裸进)时
    // state 未变但 URL 缺 cc,须落进回写补齐,不能被「双未变」拦下
    const ccNow =
      sessionsMap[projectId ?? -1]?.find((s) => s.id === sessionId)?.cc_session_id ?? null
    if (!stateChanged && routeSessionCc === ccNow) return
    // state 驱动或 URL 无参/半参:补齐地址栏(会话段出 cc,行号不出门)。
    // pendingCc 未决(深链已到、列表未到)时禁回写——此刻 cc 必为 null,
    // 回写即把深链拍成无参路径(实测踩过:URL 被 clobber 成 /chat/1)
    if (projectId != null && pendingCcRef.current == null) {
      if (routeProjectId !== projectId || routeSessionCc !== ccNow) {
        syncRoute(projectId, ccNow)
      }
    }
  }, [routeProjectId, routeSessionCc, projectId, sessionId, sessionsMap, syncRoute])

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

  // 输入框随内容自动长高(上限内不滚);清空/发送后自然回落。
  // 手动基准高(拖把手设定,2026-12-04):内容少也保持、内容多继续长;
  // null = auto 现状。下限由拖动起点保证「最下就是现在这么高」。
  const [inputBaseH, setInputBaseH] = useState<number | null>(
    () => readRememberedHeight(localStorage.getItem(RESIZE_BASE_KEY)))
  useEffect(() => {
    const el = inputRef.current
    if (el) {
      el.style.height = "auto"
      // 内容自然高:拖高手柄收矮的下限(拖到这里就恢复 auto)。挂载瞬间可能还没排版(量到 0),不记
      if (el.scrollHeight > 0) el.dataset.naturalH = String(el.scrollHeight)
      const h = Math.max(el.scrollHeight, inputBaseH ?? 0)
      el.style.height = `${h}px`
      el.style.maxHeight = inputBaseH != null ? `${Math.max(inputBaseH, el.scrollHeight)}px` : ""
    }
  }, [input, inputBaseH])

  // 两级树需要各项目的会话;当前项目另在切项目时刷新
  useEffect(() => {
    projectIdRef.current = projectId
  }, [projectId])
  useEffect(() => {
    if (projects.length === 0) return
    // 当前项目由下方的切项目 effect 专管,这里跳过免启动双拉(2026-12-11 网络瘦身)
    projects.forEach((p) => {
      if (p.id !== projectIdRef.current) void loadSessions(p.id)
    })
  }, [projects])

  // 切项目:刷新会话列表;选中会话不属于新项目时自动选其 current 线(无则 null)
  useEffect(() => {
    if (projectId == null) return
    let alive = true
    fetchSessions(projectId)
      .then((list) => {
        if (!alive) return
        setSessionsMap((prev) => ({ ...prev, [projectId]: list }))
        // URL 挂起的 cc 在此解析(深链先到、列表后到);解析不出走默认线兜底
        const want = pendingCcRef.current
        if (want != null) {
          const hit = list.find((s) => s.cc_session_id === want)
          pendingCcRef.current = null
          if (hit) {
            setSessionId(hit.id)
            return
          }
        }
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
    fetchTurnsWindow(sessionId, null)
      .then(async (res) => {
        if (!alive) return
        if (res.blocks.length > 0) {
          setHistMode("turns")
          setQueuePaused(!!res.queue_paused)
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

  // 自动同步(chat-sync v1 + P2 WS):页面可见时定时探测,fingerprint 变了
  // 才采纳;执行中过程优先由 WS 亚秒推送(P2),轮询退为兜底——WS 健康
  // (收到过至少一条 turns)降 30s 一拍,断线/未连上维持 5s。
  const fpRef = useRef<number | null>(null)

  /** 服务端轮次窗口落地(轮询与 WS 推送同一条管线;P2 抽出):
   *  切会话守卫 → 闸门位同步 → 指纹比对(没变但在途的照样采纳)→
   *  adopt 合并 → 池状态联动一拍 → 不贴底时挂新消息浮标。 */
  const adoptServerWindow = useCallback((res: TurnsResponse, sid: number) => {
    // 切会话瞬间的在途响应不许落新视图(串台 + 指纹污染)
    if (sessionIdRef.current !== sid) return
    if (res.blocks.length === 0) return
    // 闸门是内存态不产生事件:指纹相同也得刷这一位(同值 setState 自动去重)
    setQueuePaused(!!res.queue_paused)
    if (fpRef.current !== null && res.fingerprint === fpRef.current) {
      // 指纹没变,但列表里还有「执行中/排队中」:照样采纳。服务端有些改判不产生
      // 新事件(冷启动宽限到期、180 秒死轮甄别),只按指纹过滤的话界面会一直
      // 停在转圈+停止钮——2026-11-30 用户实报「已经没在工作了还显示工作中」
      if (!turnsRef.current.some((t) => t.executing || t.queued)) return
    } else {
      fpRef.current = res.fingerprint
    }
    setTurns((prev) => adoptServerTurns(prev, turnsFromBlocks(res.blocks)))
    void ccTickRef.current?.() // 新事件落屏(多为回复到达):池状态同步刷一拍,busy 不拖到下一拍
    if (!nearBottomRef.current) setHasNew(true) // 读历史不拽走,浮提示
  }, [])

  const wsSlowPollRef = useRef(false) // WS 健康 → 轮询降档
  const imBusyRef = useRef(false) // im 链路忙镜像:im-busy 轮询降档判定用
  const lastPollAtRef = useRef(0) // 上次真正发轮询的时刻(降档的节流基准)
  useEffect(() => {
    if (sessionId == null) return
    fpRef.current = null // 切会话重置指纹(首载 effect 会回填)
    wsSlowPollRef.current = false // 新会话从快档起步,收到 turns 才降档
    let alive = true
    const tick = () => {
      if (document.visibilityState !== "visible") return
      // P2 降档:WS 健康时 30s 兜底(服务端无事件的改判靠它补);否则 5s
      if (wsSlowPollRef.current && Date.now() - lastPollAtRef.current < POLL_SLOW_MS) {
        return
      }
      lastPollAtRef.current = Date.now()
      fetchTurnsWindow(sessionId, fpRef.current)
        .then((res) => {
          if (!alive) return
          adoptServerWindow(res, sessionId)
        })
        .catch(() => {})
    }
    const timer = window.setInterval(tick, POLL_FAST_MS)
    document.addEventListener("visibilitychange", tick)
    return () => {
      alive = false
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", tick)
    }
  }, [sessionId, adoptServerWindow])

  // P2 WS 推送:切会话关旧连接开新连接;鉴权 key 走 localStorage(经 getKey
  // 注入,不落日志)。收 turns 走与轮询同一条落地管线;超长轮占满窗口
  // (0 块 + has_more)时借 HTTP 放宽重取,不降级转录视图。
  useEffect(() => {
    if (sessionId == null) return
    const sock = createChatSocket({
      session: sessionId,
      getKey,
      onPollMs: (ms) => {
        wsSlowPollRef.current = ms === POLL_SLOW_MS
      },
      onTurns: (msg) => {
        if (needsWiderWindow(msg, fpRef.current)) {
          void fetchTurnsWindow(sessionId, fpRef.current)
            .then((res) => adoptServerWindow(res, sessionId))
            .catch(() => {})
          return
        }
        adoptServerWindow(msg, sessionId)
      },
    })
    return () => sock.close()
  }, [sessionId, adoptServerWindow])

  // 自动滚动:仅贴底时跟随(读历史不被拽走);历史恢复/切换后先贴底一次
  useEffect(() => {
    if (nearBottomRef.current) endRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [turns, busy])
  useEffect(() => {
    nearBottomRef.current = true
    initJumpRef.current = null // 换会话重置首跳标记
    endRef.current?.scrollIntoView()
  }, [sessionId])
  // 首屏贴底(用户实报:刷新后总停在半路,2026-12-06):历史首次填充即「即时」
  // 跳底(不走 smooth——长会话 smooth 要滚一秒多,期间 shiki 着色/图片异步
  // 撑高把目标顶走,且滚动中途触顶会把 nearBottomRef 探测置 false 关掉跟随)
  // + 600ms 补偿二跳,吃掉首波异步撑高;之后新消息仍走上面的 smooth 跟随
  useEffect(() => {
    const key = sessionId ?? "none"
    if (turns.length === 0 || initJumpRef.current === key) return
    initJumpRef.current = key
    endRef.current?.scrollIntoView()
    const t = window.setTimeout(() => endRef.current?.scrollIntoView(), 600)
    return () => window.clearTimeout(t)
  }, [turns, sessionId])

  // 会话三模式(docs/specs/2026-11-11-session-modes-design):auto/plan/bypass
  // 持久挂在会话上(CC Shift+Tab 同款循环,见 cycleMode);取代旧 ephemeral
  // planMode——持久模式才是对的持久化粒度,单次方案流用 /plan 前缀仍然可用
  const planActive = turns.some(
    (t) => t.plan?.status === "pending" || t.plan?.status === "running")
  const project = projects.find((p) => p.id === projectId) ?? null
  const sessions = projectId != null ? (sessionsMap[projectId] ?? []) : []
  const session = sessions.find((s) => s.id === sessionId) ?? null
  // 会话三模式(auto/plan/bypass)的当前值:徽标与占位文案的数据源
  const sessionMode = session?.permission_mode ?? "auto"
  const enabledModels = models.filter((m) => m.enabled)
  // 菜单选项空间随归属机器的模型来源变:订阅机器是 CC 别名,其余是网关目录
  const modelChoices = modelOptions(project?.machine, enabledModels.map((m) => m.alias))

  // 文件栏数据源:当前项目工作区(useMemo 稳定引用,key 切换时重挂载归零)
  const lockReason = projectLock(project?.machine).locked ? projectLock(project?.machine).reason : ""
  const projectFileSource = useMemo(
    () =>
      projectId == null
        ? null
        : {
            projectId, // 有它文件栏才出「仓库」tab(人类 git 操作)
            files: (path: string) => fetchFiles(projectId, path),
            file: (path: string) => fetchFile(projectId, path),
            search: (q: string) => fetchFileSearch(projectId, q),
            grep: (q: string) => fetchFileGrep(projectId, q),
            // 归属机器不可用 = 只读:省略写方法,文件栏据此不渲染保存/上传/新建/删除入口
            ...(lockReason
              ? { lockReason }
              : {
                  save: (path: string, content: string) => saveFile(projectId, path, content),
                  upload: (path: string, f: File) => uploadFile(projectId, path, f),
                  mkdir: (path: string) => mkdir(projectId, path),
                  remove: (path: string) => removeEntry(projectId, path),
                }),
          },
    [projectId, lockReason]
  )

  // 上下文占用:锚点变化(切会话)时刷新;每条新回复落定不再自动重拉
  // (2026-12-11 网络瘦身:deps 去掉 turns.length,翻页前插也省一拍)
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
  }, [cc])

  // CC 长链接状态:state 声明在上方 busy 处;这里只管心跳,并把「立刻刷一拍」
  // 挂到 ref 上——发送请求收场(拿到回复/到点放手)时马上对齐池状态,不等下一拍
  useEffect(() => {
    if (!cc) {
      ccTickRef.current = null
      return setCcLink(null)
    }
    let alive = true
    const tick = () => fetchCcLink(cc).then((l) => alive && setCcLink(l)).catch(() => {})
    ccTickRef.current = tick
    tick()
    // 2026-12-11 网络 20 倍:隐藏整跳;WS 推送健康时 60s 对账(收场的手动
    // ccTickRef 立刷不受影响,忙时变化由收场路径自行对齐)
    let n = 0
    const t = setInterval(() => {
      if (document.hidden) return
      if (wsSlowPollRef.current && ++n % 12 !== 0) return
      tick()
    }, 5000)
    return () => {
      alive = false
      clearInterval(t)
      if (ccTickRef.current === tick) ccTickRef.current = null
    }
  }, [cc])

  /** 轮次路径的「加载更早」:按 oldest_seq 游标取上一页前插,锚定视口。
   *
   *  一页可能什么都带不回来:事件窗口按 seq 硬切,整段落在超长轮体内时服务端把残轮
   *  整块裁掉(返回 0 块),或者回来的块全是列表里已有的轮(横跨两页)。这两种都不是
   *  「没有更早的了」(has_more 仍为真)——此前把它们当终点 more:false、游标也不动,
   *  第一页空就永远翻不动(2026-11-30 实测主会话从游标起连续 8 页空,第 9 页才碰到
   *  1926 事件的 955 轮的提问)。现在游标前进接着翻,一次最多 EARLIER_MAX_EMPTY_PAGES 页。 */
  async function loadEarlierTurns() {
    if (sessionId == null || loadingRef.current || turnsMore.oldest == null) return
    const sid = sessionId // 发起时刻的会话:响应回来时已切走则丢弃
    const el = scrollRef.current
    const prevHeight = el?.scrollHeight ?? 0
    const prevTop = el?.scrollTop ?? 0
    loadingRef.current = true
    setLoadingEarlier(true)
    // 本次翻页里见过的轮(含列表里已有的):setTurns 是异步的,循环里不能靠 state 判重
    const seen: Turn[] = [...turns]
    let cursor: number | null = turnsMore.oldest
    let landed = false
    let settled = false
    try {
      for (let page = 0; page < EARLIER_MAX_EMPTY_PAGES; page++) {
        const res = await fetchSessionTurns(sid, 200, cursor)
        if (sessionIdRef.current !== sid) return // 切会话竞态:旧响应不落新视图
        // 与现有轮同轮号的块不插:横跨两页的轮在上一页还会出现一次
        const fresh = freshEarlier(seen, turnsFromBlocks(res.blocks, { live: false }))
        seen.unshift(...fresh)
        cursor = res.oldest_seq ?? null
        if (fresh.length > 0) {
          landed = true
          setTurns((prev) => prependEarlier(prev, fresh))
        }
        if (fresh.length > 0 || !res.has_more || cursor == null) {
          setTurnsMore({ oldest: cursor, more: !!res.has_more })
          settled = true
          break
        }
        // 空页但还有更早:游标前进,接着翻
      }
      if (!settled) setTurnsMore({ oldest: cursor, more: true }) // 到达单次上限:下次触顶再续
      if (landed) {
        // 视口锚定:前插后把 scrollTop 补上插入的高度——用户看到的内容
        // 不动,继续上滑才露出更早(否则视口跳到新页顶部)。双 rAF:
        // 虚拟化下前插行的 ResizeObserver 实测要在 commit 后一帧才落
        // scrollHeight,单帧补偿会欠一点
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            if (el) el.scrollTop = el.scrollHeight - prevHeight + prevTop
          })
        })
      }
    } catch {
      flashMsg("加载更早失败,再上滑重试")
    } finally {
      loadingRef.current = false
      setLoadingEarlier(false)
    }
  }

  // 最新页装不满一屏:没有滚动条就发不出 scroll 事件,「触顶自动加载」永远不触发
  // (2026-11-30 实测主会话首屏只剩 3 个气泡、555px = 视口高,桌面端怎么滚都翻不出
  // 更早的)。装不满且有更早就主动翻一页;翻出来还装不满会再触发,直到溢出或没有更早。
  // 不看 busy:这是补首屏,视口有锚定,不与流式内容抢滚动
  useEffect(() => {
    if (sessionId == null || histMode !== "turns" || !turnsMore.more) return
    const el = scrollRef.current
    if (!el || el.scrollHeight > el.clientHeight + 60) return
    void loadEarlierTurns()
    // loadEarlierTurns 随渲染更新;真正决定要不要重跑的只有这几项
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [turns, turnsMore, sessionId, histMode])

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

  /** P1 失败闸门恢复:清暂停标记,排队的消息按序继续;成功后立即刷新
   *  (闸门开合都是内存态,指纹可能没变,等下一拍轮询会慢半拍)。 */
  const resumePausedQueue = useCallback(async () => {
    const sid = sessionIdRef.current
    if (sid == null) return
    try {
      await resumeQueueApi(sid)
      setQueuePaused(false)
      await reloadTurns()
      void ccTickRef.current?.() // 队列重新喂入:池状态同步刷一拍
    } catch (e) {
      flashMsg(errText(e, "恢复失败"))
    }
  }, [reloadTurns])

  /** 新会话:只建并在网页侧选中,不调 select——不动微信端当前指针。
   *  pid 可带(桌面左栏跨项目新建,先切项目);成功广播 ogw:session-created
   *  供左栏树刷列表(树自己拉的那份 sessions 不与本 hook 同源)。 */
  async function newSession(pid?: number) {
    const target = pid ?? projectId
    if (target == null) return
    try {
      const created = await createSession(target)
      await loadSessions(target)
      if (pid != null && pid !== projectId) setProjectId(pid)
      setSessionId(created.id)
      window.dispatchEvent(new CustomEvent("ogw:session-created", { detail: { pid: target } }))
    } catch (e) {
      flashMsg(errText(e, "新建会话失败"))
    }
  }

  // 桌面左栏「新建聊天」(12-05 实报"没走设定逻辑"):SessionPane 是导航层
  // 够不到本 hook,经 ogw:new-session 事件触发同款 newSession——真建会话
  // +网页侧选中,而非只 navigate(项目根再点即同 URL 零反应)。
  useEffect(() => {
    const onNew = (ev: Event) => {
      void newSession((ev as CustomEvent<{ pid: number | null }>).detail?.pid ?? undefined)
    }
    window.addEventListener("ogw:new-session", onNew)
    return () => window.removeEventListener("ogw:new-session", onNew)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])

  // ---- composer 能力:附件暂存 / 急停杀任务 / 模型左置 ----
  // Codex 桌面端模式:选文件只进内存暂存,点发送才真正上传——不发=零上传
  // 零孤儿(旧实现选完就落服务器,消息不发就留下孤儿文件)
  const [pending, setPending] = useState<File[]>([]) // 暂存附件(未上传)
  const fileInputRef = useRef<HTMLInputElement>(null)
  // 并发期各请求自带 controller;急停全掐——服务端 abort 才是停止的真源
  const abortsRef = useRef(new Set<AbortController>())
  // 选中引用暂存(附件同族的草稿,未发送):QuotePopover 广播 ogw:quote-add
  // 这里攒批(原则四:反馈攒批发),send 时序列化进 text、失败还原(§4.1/§4.2)
  const [quotes, setQuotes] = useState<FileQuote[]>([])
  // 挂载期监听选中引用入批(照 ogw:new-session 先例,事件桥进 hook);
  // remove/clear 服务绘制的撤销/重做/垃圾桶——页面笔划与 chips 双向同步
  useEffect(() => {
    const onQuoteAdd = (ev: Event) => {
      const q = (ev as CustomEvent<FileQuote>).detail
      if (q != null) setQuotes((qs) => [...qs, q])
    }
    const onQuoteRemove = (ev: Event) => {
      const d = (ev as CustomEvent<{ path: string; variant?: string }>).detail
      if (d?.path == null) return
      setQuotes((qs) => {
        for (let i = qs.length - 1; i >= 0; i--) {
          if (qs[i].path === d.path && (qs[i].variant ?? (qs[i].from > 0 ? "lines" : "text")) === (d.variant ?? "draw")) {
            return [...qs.slice(0, i), ...qs.slice(i + 1)]
          }
        }
        return qs
      })
    }
    const onQuoteClear = (ev: Event) => {
      const d = (ev as CustomEvent<{ path: string; variant?: string }>).detail
      if (d?.path == null) return
      const v = d.variant ?? "draw"
      setQuotes((qs) =>
        qs.filter((q) => !(q.path === d.path && (q.variant ?? (q.from > 0 ? "lines" : "text")) === v)),
      )
    }
    window.addEventListener("ogw:quote-add", onQuoteAdd)
    window.addEventListener("ogw:quote-remove", onQuoteRemove)
    window.addEventListener("ogw:quote-clear", onQuoteClear)
    return () => {
      window.removeEventListener("ogw:quote-add", onQuoteAdd)
      window.removeEventListener("ogw:quote-remove", onQuoteRemove)
      window.removeEventListener("ogw:quote-clear", onQuoteClear)
    }
  }, [])
  // 切项目清暂存:还没上传,清掉零残留;引用是项目内文件的坐标,跟着清
  useEffect(() => {
    setPending([])
    setQuotes([])
  }, [projectId])

  /** 附件暂存(纯本地,不落服务器);同名同大小去重。
   *  入口三合一:文件选择器 / 剪贴板粘贴 / 拖放——粘贴截图自动命名,
   *  文本不拦截(默认进输入框,能粘多少粘多少)。 */
  function stageFiles(files: FileList | File[] | null) {
    if (projectLock(project?.machine).locked) return // 附件会写进归属机器的 uploads/,不可用时拒绝(粘贴/拖入同路径)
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
        const res = await fetch(`/api/projects/${pid}/upload`, {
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

  /** 停止:掐断本地请求 + 只杀本会话线的 claude 子进程(不连坐同项目
   *  其他对话);锚点缺失(新会话未落 cc id)退全局急停兜底。 */
  async function killRunning() {
    for (const c of abortsRef.current) c.abort()
    try {
      const res = await fetch("/api/abort", {
        method: "POST",
        headers: { "X-Admin-Key": getKey(), "Content-Type": "application/json" },
        body: JSON.stringify({ cc_session_id: session?.cc_session_id ?? null }),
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

  /** 会话三模式循环(CC Shift+Tab 同款):auto → plan → bypass → auto;
   *  持久 PATCH 到会话,全放权有确认门(危险模式,不静默切换)。 */
  async function cycleMode() {
    if (!session) return
    const order = ["auto", "plan", "bypass"] as const
    const cur = (session.permission_mode ?? "auto") as "auto" | "plan" | "bypass"
    const next = order[(order.indexOf(cur) + 1) % order.length]
    if (
      next === "bypass"
      && !window.confirm(
        "切到【全放权】?CC 将零询问自动执行一切操作(含删改/外发)。"
      )
    )
      return
    try {
      const updated = await patchSession(session.id, { permission_mode: next })
      setSessionsMap((prev) => ({
        ...prev,
        [updated.project_id]: (prev[updated.project_id] ?? []).map((s) =>
          s.id === updated.id ? updated : s
        ),
      }))
    } catch (e) {
      flashMsg(errText(e, "切换模式失败"))
    }
  }

  // 轮询执行中的方案,终态落卡片(3s 一拍,running 清单空则不设拍)。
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

  // 命令面板预填通道(Ctrl+K 选指令→这里接收):写入输入框并聚焦。
  // 事件来自全局 CommandPalette,useChat 不感知面板存在。
  useEffect(() => {
    const onPrefill = (ev: Event) => {
      const text = (ev as CustomEvent<{ text: string }>).detail?.text
      if (text == null) return
      setInput(text)
      setCmdClosed(false)
      inputRef.current?.focus()
    }
    window.addEventListener("ogw:prefill", onPrefill)
    return () => window.removeEventListener("ogw:prefill", onPrefill)
  }, [])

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

  async function send(textArg?: string, opts?: { interrupt?: boolean }) {
    const raw = (textArg ?? input).trim()
    if (!raw || !project) return // busy 不再拦截:进行中发送=池内排队
    if (projectLock(project.machine).locked) return // 归属机器不可用:UI 已禁用,这里兜底
    const planTask = raw.match(/^\/plan\s+([\s\S]+)$/) // 从 raw 提取,勿用序列化后文本
    if (planTask) {
      const task = planTask ? planTask[1].trim() : raw
      await sendPlan(project.id, sessionId ?? undefined, task)
      return
    }
    // 引用只属于输入框草稿(原则三):跟随按钮的 followUp(send(textArg))不带
    const qs = textArg == null ? quotes : []
    const text = serializeQuotes(raw, qs) // 引用块追加在正文后,后端零改动(D1-A)
    const files = pending
    setInput("")
    setPending([])
    setQuotes([]) // 与 setPending 同位置清空;失败在 catch 还原
    setError("")
    // 乐观 user 气泡存序列化后全文:轮询去重/移除/回显反解都按全文匹配(§4.2)
    setTurns((t) => [...t, { role: "user", text, at: new Date().toISOString() }])
    nearBottomRef.current = true // 自己发的消息:无条件跟随到底
    setInflight((n) => n + 1)
    const ctrl = new AbortController()
    abortsRef.current.add(ctrl)
    // 回显基线:仅旧后端同步响应(发版窗口兼容)的落位仍需要
    const baseline = maxUserTurnNo(turnsRef.current)
    try {
      // 发送时刻才上传附件(Codex 式):上传与消息同事务,任一失败整条不发
      const attachments = await uploadPending(project.id)
      // P4:几百毫秒拿到受理句柄即收场,不再挂起等整轮——300s 到点放手、
      // 反代 524、链路重发整族问题没有存在前提;回复由轮询/WS 带回
      const data = await sendChat({
        project_id: project.id,
        text,
        attachments,
        ...(sessionId != null ? { session_id: sessionId } : {}),
        ...(opts?.interrupt ? { interrupt: true } : {}),
      }, ctrl.signal)
      if (data.async_) {
        // 受理即回:乐观气泡补上服务端派的轮号——轮询接回按轮号去重,
        // 不再依赖「相邻同文本」匹配;新线首轮刷新列表让线露出
        const ownTurn = data.turn_no ?? null
        if (ownTurn != null) {
          setTurns((t) => {
            const i = t.findIndex(
              (x) => x.role === "user" && x.turnNo == null && x.text === text)
            return i >= 0
              ? t.map((x, j) => (j === i ? { ...x, turnNo: ownTurn } : x))
              : t
          })
        }
        void loadSessions(project.id)
        // 方案会话模式轮:待审方案不再随 HTTP 返回,改探测轮询挂卡
        if (ownTurn != null && (session == null || sessionMode === "plan")) {
          watchPendingPlan(ownTurn)
        }
      } else {
        // 旧后端同步形态(发版窗口):回复就位逻辑照旧
        await settleSyncReply(data, text, baseline)
        void loadSessions(project.id)
      }
    } catch (e) {
      setInput(raw) // 失败还原输入(草稿原文):引用块由 setQuotes 还原成 chips,不进输入框
      setPending(files) // 暂存附件还原:File 还在内存,零丢失零重传
      setQuotes(qs) // 引用还原:重发时重新序列化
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
      // 本地请求收场:busy 立刻改由池状态接手(不等下一拍 5s,指示器不闪)
      void ccTickRef.current?.()
    }
  }

  /** 旧后端同步响应的回复落位(P4 发版窗口兼容;新后端 async_ 恒 true 不走这)。 */
  async function settleSyncReply(
    data: ChatSendResult, text: string, baseline: number
  ) {
    let plan: PlanItem | undefined
    if (data.plan_id != null) {
      try {
        plan = { ...(await getPlan(data.plan_id)), chat_session_id: sessionId }
      } catch {
        plan = undefined
      }
    }
    const own = ownTurnNo(turnsRef.current, text, baseline)
    setTurns((t) => {
      const i = own == null
        ? -1
        : t.findIndex((x) => x.role === "assistant" && x.turnNo === own)
      if (i >= 0 && (t[i].executing || t[i].queued)) {
        return t.map((x, j) => (j === i
          ? {
              ...x, text: plan ? "" : data.reply, duration: data.duration_sec,
              executing: false, queued: false,
              at: x.at ?? new Date().toISOString(),
              ...(plan ? { plan } : {}),
            }
          : x))
      }
      const last = t[t.length - 1]
      if (last?.role === "assistant" && last.turnNo != null && last.executing) {
        return t.map((x) => (x === last
          ? { ...x, text: data.reply, duration: data.duration_sec, executing: false }
          : x))
      }
      return [...t, {
        role: "assistant", text: plan ? "" : data.reply, duration: data.duration_sec,
        ...(plan ? { plan } : {}),
        at: new Date().toISOString(),
      }]
    })
  }

  // P4:方案会话模式轮的挂卡探测。待审方案(全局唯一 pending,新顶旧)不随
  // 发送返回——3s 轮询 /api/chat/pending-plan,出现新 id 即挂到自己的轮上;
  // 轮终态后多留两拍兜 result 与落方案的间隙,仍无则收
  const pendingPlanTimerRef = useRef(0)
  useEffect(() => () => window.clearInterval(pendingPlanTimerRef.current), [])
  function watchPendingPlan(ownTurn: number) {
    window.clearInterval(pendingPlanTimerRef.current)
    let prevId: number | null = null
    let armed = false // 基线快照拿到后才开判定(顶掉语义:新 id 才是这一轮的)
    let sawTurn = false // 见过该轮的 assistant 才开始判终态(否则轮询没接回就会误判)
    let doneTicks = 0
    const stop = () => window.clearInterval(pendingPlanTimerRef.current)
    const tickFn = async () => {
      try {
        const cur = await fetchPendingPlan()
        if (armed && cur != null && cur.id !== prevId) {
          const plan = cur
          setTurns((t) => {
            const i = t.findIndex(
              (x) => x.role === "assistant" && x.turnNo === ownTurn)
            return i >= 0 ? t.map((x, j) => (j === i ? { ...x, plan } : x)) : t
          })
          stop()
          return
        }
        prevId = cur?.id ?? null
        armed = true
      } catch {
        /* 下拍再试 */
      }
      const asst = turnsRef.current.find(
        (x) => x.role === "assistant" && x.turnNo === ownTurn)
      if (asst) sawTurn = true
      if (sawTurn && asst && !asst.executing && !asst.queued) doneTicks += 1
      if (doneTicks >= 3) stop() // 终态后两拍(当前拍+2)仍无方案:不是方案轮
    }
    void tickFn() // 首拍:基线快照
    pendingPlanTimerRef.current = window.setInterval(() => void tickFn(), 3000)
  }

  // GenUI 卡片「跟进」入口:引用恒定。气泡组件是 memo 的,但 send 每次渲染都是新函数,
  // 调用点写 onFollowUp={(p) => send(p)} 等于给每个气泡每次都换一个 prop → memo 全部
  // 失效 → 计时器每秒 + 四路轮询每次落地都把全部气泡重渲染、markdown 重新解析
  // (2026-11-30 实测 122 个气泡每拍 ~90ms)。这里用 ref 转发到最新的 send
  const sendRef = useRef(send)
  useEffect(() => {
    sendRef.current = send
  })
  const followUp = useCallback((prompt: string) => void sendRef.current(prompt), [])

  /** 修改人类消息:原文回填输入框,编辑后手动重发(Codex 式铅笔)。
   *  只回填不聚焦——手机端不弹键盘打扰,桌面看得到输入框内容即达意。 */
  const refill = useCallback((text: string) => setInput(text), [])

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
      // 12-05 审计修复:失败只闪错——乐观 /plan 气泡残留呈「已发出」假象,
      // 输入文本也丢了。补对称回滚:文本回输入框,按内容摘掉刚追加的乐观轮。
      flashMsg(errText(e, "出方案失败"))
      setInput(`/plan ${task}`)
      setTurns((t) => {
        const last = t[t.length - 1]
        return last?.role === "user" && last.turnNo == null && last.text === `/plan ${task}`
          ? t.slice(0, -1)
          : t
      })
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
   * (header 会话名/移动端列表同源派生,不需要额外同步)。 */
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

  // ---- 事件接线(两版 UI 直接挂):textarea 三件套 + 消息流滚动 ----

  /** 输入变化:同步 state 并重开指令面板(此前 Esc 关闭过)。 */
  function handleInputChange(e: ReactChangeEvent<HTMLTextAreaElement>) {
    setInput(e.target.value)
    setCmdClosed(false)
  }

  /** 粘贴:文件(截图/复制的文件)→ 暂存 chips;纯文本不拦截,默认进输入框。 */
  function handleInputPaste(e: ReactClipboardEvent<HTMLTextAreaElement>) {
    const { files } = clipboardFiles(e.clipboardData)
    if (files.length) {
      e.preventDefault()
      stageFromDataTransfer(e.clipboardData)
    }
  }

  /** 键盘:输入法组合期一律放行(组合中 Enter 是上屏不是发送,方向键留给
   *  候选窗翻页——手机+中文主场景);Shift+Tab 切 Plan 模式;面板开着时
   *  ↑↓ 选择、Enter/Tab 补全、Esc 关闭;Enter 发送。 */
  function handleInputKeyDown(e: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return
    if (e.key === "Tab" && e.shiftKey) {
      e.preventDefault() // Shift+Tab:会话三模式循环(CC 原生同款)
      void cycleMode()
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
  }

  /** 消息流滚动:贴底探测(hasNew 浮钮的开关)+ feed 触顶自动加载更早
   *  (iOS 橡皮筋拉动同样触发)。 */
  function handleScroll(e: ReactUIEvent<HTMLDivElement>) {
    const el = e.currentTarget
    nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120
    if (nearBottomRef.current) setHasNew(false)
    if (el.scrollTop < 60 && !loadingRef.current && !busy) {
      if (histMode === "turns" && turnsMore.more) {
        void loadEarlierTurns()
      } else if (histMode === "legacy" && turns.length >= histLimit) {
        loadingRef.current = true
        setLoadingEarlier(true)
        setHistLimit((l) => l + 60) // legacy:重拉更大窗口,数据回来关 loading
      }
    }
  }

  /** 「有新对话」浮钮:清提示并滚到底。 */
  function jumpToBottom() {
    setHasNew(false)
    endRef.current?.scrollIntoView({ behavior: "smooth" })
  }

  /** 指令按钮(/ 显式入口,移动端无键盘也能开面板):往输入框插斜杠。 */
  function openCmdPanel() {
    setInput((v) => (v.startsWith("/") ? v : "/" + v))
    setCmdClosed(false)
  }

  /** 选中指令/技能(面板点按或空态示例指令):整词写入输入框。 */
  function typeCommand(text: string) {
    setInput(text)
    setCmdClosed(false)
  }

  return {
    // 基础数据
    projects,
    project,
    projectId,
    setProjectId,
    sessions,
    sessionsMap,
    session,
    sessionId,
    setSessionId,
    // 模型
    enabledModels,
    modelChoices,
    refreshModels,
    changeModel,
    modelMenu,
    setModelMenu,
    modelMenuRef,
    // 上下文弹卡
    ctxUsage,
    ctxMenu,
    setCtxMenu,
    ctxMenuRef,
    // 消息流
    turns,
    histMode,
    loadingEarlier,
    scrollRef,
    endRef,
    handleScroll,
    hasNew,
    jumpToBottom,
    // 输入与发送
    input,
    setInput,
    inputRef,
    handleInputChange,
    handleInputPaste,
    handleInputKeyDown,
    send,
    followUp,
    refill,
    sessionMode,
    cycleMode,
    planActive,
    // 附件
    pending,
    setPending,
    stageFiles,
    stageFromDataTransfer,
    fileInputRef,
    // 选中引用(B4 chips 消费)
    quotes,
    setQuotes,
    // 指令面板
    cmdOpen,
    cmdMatches,
    cmdIdx,
    setCmdIdx,
    setCmdClosed,
    cmdSel,
    openCmdPanel, inputBaseH, setInputBaseH,
    typeCommand,
    // 执行状态
    busy,
    imBusy,
    imTask,
    error,
    killRunning,
    // P1 失败闸门
    queuePaused,
    resumePausedQueue,
    // 会话管理
    newSession,
    pickSession,
    removeSession,
    renaming,
    setRenaming,
    commitRename,
    collapsed,
    toggleProject,
    rewindTo,
    planAction,
    // 长链接与锚点
    ccLink,
    copiedAnchor,
    copyAnchor,
    // 文件面板
    filesOpen,
    setFilesOpen,
    projectFileSource,
  }
}

/** 供 UI 引用的视图类型:Desktop/Mobile 的唯一 props。 */
export type ChatView = ReturnType<typeof useChat>

/** 补全前缀:指令 /、技能 #(点名包);项目级技能/连接器自动随行不在面板 */
export function cmdPrefix(c: { kind?: string }): string {
  return c.kind === "skill" ? "#" : "/"
}

/** localStorage 数字读回:缺失/脏值一律 null(持久过期让兜底逻辑接管)。 */
function numberOrNull(v: string | null): number | null {
  const n = Number(v)
  return v != null && v !== "" && Number.isInteger(n) ? n : null
}

/** 最新事件窗口(首载与 5s 轮询共用):默认窗口被一个超长轮占满(0 块但
 *  has_more)时放宽到上限 500 条重取——拿回完整的最后一轮,不误回退转录视图
 *  (判据与缘由见 needsWiderWindow)。 */
/** 「加载更早」单次最多连翻多少页:一页 200 条事件,12 页 = 2400 条,够跨过目前最长的轮(1926)。 */
const EARLIER_MAX_EMPTY_PAGES = 12

async function fetchTurnsWindow(sid: number, knownFp: number | null) {
  const res = await fetchSessionTurns(sid)
  return needsWiderWindow(res, knownFp) ? fetchSessionTurns(sid, 500) : res
}

/** 轮次块 → 渲染 Turn[](纯函数,可单测)。 */

/** legacy 转录 → 渲染 Turn[](无步骤/无外键回执,时间对齐注入)。 */
function legacyTurns(h: Awaited<ReturnType<typeof fetchSessionHistory>>): Turn[] {
  return h.map((m) => ({
    role: m.role as "user" | "assistant",
    text: m.text,
    at: m.ts ?? undefined,
    deliveries: m.deliveries,
  }))
}
