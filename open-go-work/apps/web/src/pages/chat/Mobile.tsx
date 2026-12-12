/** 对话页移动版(<768px):纵向堆叠单列——顶栏面包屑 + 「会话」按钮唤
 *  全屏会话列表(替代桌面左树)+ 全宽消息流/输入卡/审批卡。逻辑全在
 *  @/hooks/useChat,此处只渲染。触控目标≥40px、去 hover 语义(hover→
 *  点按)、长文本 truncate/break-all、密度收紧(延续 open-go-work 设计语言)。 */
import { MachineBadge, MachineLockBanner } from "@/components/MachineBadge"
import { projectLock, REMOTE_UNSUPPORTED_TEXT, sendButtonDisabled } from "@/lib/machines"
import { toast } from "sonner"
import { useEffect, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import { Activity, ArrowUp, CheckCircle2, ChevronDown, FastForward, FolderCog, FolderOpen, Menu, PanelRight, Pencil, Plus, Settings, Square, SquareSlash, Trash2, X, Zap } from "lucide-react"
import type { WorkbenchSlot } from "./workbench"
import { NewProjectCard } from "@/components/NewProjectCard"
import { FilePanel } from "@/pages/FilePanel"
import { ApprovalCard } from "@/components/ApprovalCard"
import { persistBaseHeight } from "@/lib/inputResize"
import { cn } from "@/lib/utils"
import { useSessionResources } from "@/hooks/useSessionResources"
import { cmdPrefix, type ChatView } from "@/hooks/useChat"
import { relToProject } from "@/lib/turnChanges"
import type { Turn } from "@/lib/turns"
import { Sheet } from "@/components/Sheet"
import { deleteProject } from "@/lib/projectsApi"
import { VirtualTurns } from "./VirtualTurns"
import { VIRTUALIZE_MIN } from "./turnVirtual"
import {
  CmdPanel,
  InputResizeBar,
  CtxPopup,
  cwdTail,
  DispatchCopy,
  EmptyHero,
  ResPanel,
  ExecIndicator,
  statusSlotFor,
  MTurnBubble,
  NewMsgsPill,
  PendingChips,
  QuoteChips,
  CtxGauge,
  Daybreak,
  QueuePausedBar,
  turnDayKey,
  CtxNum,
} from "./shared"

/** 远端项目不支持回退。模块级常量引用:保持气泡 memo 稳定 */
const rejectRemoteRewind = async (): Promise<void> => {
  toast.error(`回退:${REMOTE_UNSUPPORTED_TEXT}`)
}

export function Mobile({ chat, workbench }: { chat: ChatView; workbench: WorkbenchSlot }) {
  // 会话列表开关:纯 UI 状态(全屏覆盖层),不进 shared 逻辑
  const [sesOpen, setSesOpen] = useState(false)
  const navigate = useNavigate()
  // 项目快切 sheet(输入条项目区胶囊点开)
  const [projSheet, setProjSheet] = useState(false)
  // 模型切换 sheet(工具栏模型图标点开):菜单不走 chat 的 modelMenu——
  // 工具栏 overflow-hidden(收缩链兜底)会裁掉 absolute 弹层,手机实拍
  // 2026-11-26:点击模型/上下文后弹层完全不可见;改底部 sheet 免疫裁剪
  const [modelSheet, setModelSheet] = useState(false)
  const {
    projects, sessionsMap, projectId, setProjectId, sessions, setSessionId,
    collapsed, toggleProject, sessionId,
    pickSession, renaming, setRenaming, commitRename, removeSession, newSession,
    project, session, ccLink, filesOpen, setFilesOpen,
    scrollRef, handleScroll, loadingEarlier, turns, planAction, rewindTo,
    busy, imTask, error, hasNew, jumpToBottom, endRef,
    queuePaused, resumePausedQueue,
    pending, setPending, input, setInput, cmdOpen, cmdMatches, cmdIdx,
    quotes, setQuotes,
    inputRef, handleInputChange, handleInputPaste, handleInputKeyDown,
    sessionMode, cycleMode, planActive, inputBaseH, setInputBaseH,
    refreshModels, changeModel, modelChoices,
    ctxUsage, ctxMenu, setCtxMenu, ctxMenuRef,
    fileInputRef, stageFiles, stageFromDataTransfer, killRunning, send, followUp, refill,
    openCmdPanel, typeCommand, projectFileSource,
  } = chat

  const { data: resData, summary: resSummary, open: resOpen, setOpen: resSetOpen } = useSessionResources(sessionId)
  const lock = projectLock(project?.machine)
  const senders = [...new Set(chat.projects.map((p) => p.sender))]

  // 事件桥接线(B5,§5.2,与 Desktop 同款):消息流 file:line 链接 / 引用
  // chip 广播 ogw:open-file → 开文件面板 + 目标暂存下传(面板挂载后
  // openAt 跳转)。必须在页面级监听再以 props 下传——面板是 filesOpen
  // 条件挂载,事件派发时面板可能还没挂,面板内监听会错过
  const [pendingOpen, setPendingOpen] = useState<{ path: string; line?: number } | null>(null)
  useEffect(() => {
    const onOpenFile = (ev: Event) => {
      const d = (ev as CustomEvent<{ path: string; line?: number }>).detail
      if (d?.path == null) return
      setPendingOpen({ path: d.path, line: d.line })
      setFilesOpen(true)
    }
    window.addEventListener("ogw:open-file", onOpenFile)
    return () => window.removeEventListener("ogw:open-file", onOpenFile)
  }, [setFilesOpen])
  // 每轮更改长按(ogw:open-diff,与 Desktop 同款):拉开文件面板落轮快照
  // diff 大视图;绝对路径换项目相对(项目外=纯 diff 视图)
  const [pendingDiff, setPendingDiff] = useState<{
    rel: string | null; sessionId: number; turnNo: number; abs: string
  } | null>(null)
  useEffect(() => {
    const onOpenDiff = (ev: Event) => {
      const d = (ev as CustomEvent<{ abs: string; sessionId: number; turnNo: number }>).detail
      if (d?.abs == null) return
      setPendingDiff({
        rel: relToProject(d.abs, project?.cwd),
        sessionId: d.sessionId, turnNo: d.turnNo, abs: d.abs,
      })
      setFilesOpen(true)
    }
    window.addEventListener("ogw:open-diff", onOpenDiff)
    return () => window.removeEventListener("ogw:open-diff", onOpenDiff)
  }, [setFilesOpen, project?.cwd])
  // 收面板即清待跳转:重开(文件图标)不重放旧目标(两个收口:头部切换钮/面板 onClose)
  const closeFiles = () => {
    setPendingOpen(null)
    setPendingDiff(null)
    setFilesOpen(false)
  }

/** 空态延迟出镜(2026-12-11 体验,与 Desktop 同款):切会话瞬间空屏
 *  <300ms 是加载而非真空,工牌等一拍再出。注意必须在详情态早退之前——
 *  hooks 不得条件调用(oxlint rules-of-hooks 点名过,2026-12-11) */
const [emptyReady, setEmptyReady] = useState(true)
useEffect(() => {
  if (turns.length > 0) return setEmptyReady(true)
  setEmptyReady(false)
  const t = window.setTimeout(() => setEmptyReady(true), 300)
  return () => window.clearTimeout(t)
}, [sessionId, turns.length])

/** 尾部追加进场动画(与 Desktop 同款,判定规则见 Desktop 注释) */
const enterFromRef = useRef<{ len: number; lastNo: number | null }>({ len: 0, lastNo: null })
useEffect(() => {
  enterFromRef.current = {
    len: turns.length,
    lastNo: turns.length > 0 ? (turns[turns.length - 1].turnNo ?? null) : null,
  }
}, [turns])
useEffect(() => { enterFromRef.current = { len: 0, lastNo: null } }, [sessionId])
const enterFor = (t: Turn, i: number): boolean => {
  const { len, lastNo } = enterFromRef.current
  if (len <= 0 || i < len) return false
  if (t.turnNo == null || lastNo == null) return true
  return t.turnNo > lastNo
}

  /** 快切项目(输入条项目区):切项目 + 落到该项目当前/首条会话线;
   *  无线则置空——发消息即新建线。(与 Desktop 同款,浮层形态不同) */
  const pickProject = (pid: number) => {
    if (pid === projectId) return
    setProjectId(pid)
    const lines = sessionsMap[pid] ?? []
    setSessionId(lines.find((s) => s.is_current)?.id ?? lines[0]?.id ?? null)
  }

  /** 删除项目(2026-12-11 开放,与项目树同款二次确认文案) */
  const delProject = async (p: { id: number; name: string; node_id?: number | null }) => {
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
    setProjSheet(false)
    navigate("/projects")
  }

  /** 项目详情态(IA 2026-11-23):整页切换,返回回到会话。 */
  if (workbench.detailPid != null && workbench.detailNode) {
    return (
      <div className="flex h-[calc(100dvh-6.75rem-env(safe-area-inset-bottom))] flex-col">
        <header className="flex items-center gap-1 border-b border-border pb-2">
          <button
            title="返回会话"
            aria-label="返回会话"
            onClick={workbench.closeDetail}
            className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
          >
            <ChevronDown className="size-5 rotate-90" strokeWidth={2} />
          </button>
          <div className="min-w-0 flex-1 truncate text-sm">
            <span className="text-muted-foreground/70">项目详情</span>
            <span className="mx-1.5 text-muted-foreground/40">/</span>
            <span className="font-medium">
              {chat.projects.find((x) => x.id === workbench.detailPid)?.name ?? "…"}
            </span>
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto py-4">
          <div className="px-2 pb-4">{workbench.detailNode}</div>
        </div>
      </div>
    )
  }

  /** 选会话(移动):切线即关列表回到消息流。 */
  function pickAndClose(s: Parameters<typeof pickSession>[0]) {
    pickSession(s)
    setSesOpen(false)
  }

  // 「执行中」同一时刻只画一处(与 Desktop 同款):进行中的轮把执行行画进气泡
  const liveSlot = busy ? <ExecIndicator busy={busy} imTask={imTask} /> : undefined
  const executing = turns.some((t) => t.executing)
  // 排队中的轮不挂执行行:合并成一条排队提示,画在最后一条排队消息后面(与 Desktop 同款)
  const statusCtx = {
    live: liveSlot,
    queuedIdx: turns.flatMap((t, i) => (t.queued ? [i] : [])),
    executing,
  }

  /** 单轮行渲染:短会话全渲染与长会话虚拟化共用(与 Desktop 同款,
   *  Mobile 无目录轨,不带 data-turn-idx 锚点) */
  const renderTurn = (t: Turn, i: number, enter = false) => {
    const day = turnDayKey(t.at)
    const prevDay = i > 0 ? turnDayKey(turns[i - 1].at) : null
    return (
      <div key={t.turnNo != null ? `${t.role[0]}${t.turnNo}` : i} className={enter ? "anim-fade-up" : undefined}>
        {day && day !== prevDay && (
          <Daybreak date={new Date(t.at!).getFullYear() !== new Date().getFullYear()
            ? new Date(t.at!).toLocaleDateString("zh-CN", { year: "numeric", month: "long", day: "numeric" })
            : new Date(t.at!).toLocaleDateString("zh-CN", { month: "long", day: "numeric" })} />
        )}
        <MTurnBubble
          turn={t}
          projectId={project?.id}
          sessionId={sessionId ?? undefined}
          onPlanAction={planAction}
          onRewind={lock.remote ? rejectRemoteRewind : rewindTo}
          onFollowUp={followUp}
          onEdit={refill}
          live={statusSlotFor(t, i, statusCtx)}
        />
      </div>
    )
  }
  return (
    <div className="flex h-[calc(100dvh-6.75rem-env(safe-area-inset-bottom))] flex-col">
      {/* 顶栏:会话入口 + 面包屑 + 文件面板;CC 长链接状态点随行 */}
      <header className="border-b border-border py-1 pb-1.5">
        <div className="flex items-center gap-1">
          <button
            title="会话列表"
            aria-label="会话列表"
            onClick={() => setSesOpen(true)}
            className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
          >
            <Menu className="size-4.5" strokeWidth={1.75} />
          </button>
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
            {/* 瘦身条(23:54 拍板):项目/会话名撤下,只留会话锚 id+命脉点 */}
            {session?.cc_session_id && (
              <div className="flex items-center gap-1">
                <span
                  className={
                    "inline-block size-1.5 shrink-0 rounded-full " +
                    (ccLink?.alive ? "bg-primary" : "bg-muted-foreground/30")
                  }
                  title={ccLink?.alive
                    ? `CC 长链接:保持中${ccLink.busy ? "(处理中)" : `,空闲 ${ccLink.idle_sec}s`}`
                    : "CC 长链接:已回收,下条消息冷启动重起"}
                />
                <span className="truncate font-mono text-[10px] text-muted-foreground/70">
                  {session.cc_session_id.slice(0, 8)}
                </span>
              </div>
            )}
          </div>
          {resOpen && (
            <div className="anim-fade-up fixed inset-0 z-40 bg-black/40" onClick={() => resSetOpen(false)} />
          )}
          {resOpen && sessionId != null && (
            <div className="anim-fade-up fixed inset-x-2 bottom-2 z-50">
              <ResPanel data={resData ?? { active: false, last: null }} />
            </div>
          )}
          {sessionId != null && (
            <button
              title="会话资源(CPU/内存)"
              aria-label="会话资源"
              onClick={() => resSetOpen(true)}
              className="flex size-10 shrink-0 items-center justify-center gap-0.5 rounded-full text-[11px] tabular-nums text-muted-foreground transition-colors active:bg-muted active:text-foreground"
            >
              <Activity className="size-4" strokeWidth={1.75} />
              {resSummary ? resSummary.split(" · ")[0] : ""}
            </button>
          )}
          <button
            title="项目工作区文件"
            aria-label="项目工作区文件"
            onClick={() => (filesOpen ? closeFiles() : setFilesOpen(true))}
            className={cn(
              "flex size-10 shrink-0 items-center justify-center rounded-full transition-colors",
              filesOpen
                ? "bg-primary/10 text-primary"
                : "text-muted-foreground active:bg-muted active:text-foreground"
            )}
          >
            <PanelRight className="size-4" strokeWidth={1.75} />
          </button>
        </div>
      </header>

      {/* 消息流:全宽纵向,feed 触顶自动加载更早 */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 min-w-0 flex-1 overflow-y-auto pt-2 pb-2"
      >
        <div className="w-full space-y-4 px-2 pb-1">
        {loadingEarlier && (
          <div className="mx-auto flex items-center gap-1.5 py-1 text-[11px] text-muted-foreground">
            <span className="size-1.5 animate-pulse rounded-full bg-primary" /> 加载更早…
          </div>
        )}
        {turns.length === 0 && emptyReady && (
          <EmptyHero projectName={project?.name} onSample={typeCommand} />
        )}
        {/* 长会话虚拟化:短会话(<VIRTUALIZE_MIN)原样全渲染,行为不变 */}
        {turns.length >= VIRTUALIZE_MIN ? (
          <VirtualTurns
            turns={turns}
            scrollRef={scrollRef}
            keyPrefix={`m${sessionId ?? 0}`}
            renderRow={renderTurn}
          />
        ) : (
          turns.map((t, i) => renderTurn(t, i, enterFor(t, i)))
        )}
        {busy && !executing && statusCtx.queuedIdx.length === 0 && (
          <ExecIndicator busy={busy} imTask={imTask} />
        )}
        {/* AI 向你决策的卡(计划审批/提问/放行)嵌在消息流里,全宽出场 */}
        <ApprovalCard sessionId={session?.cc_session_id ?? null} />
        {/* P1 失败闸门黄条(12-05 审计接线):上一轮失败,排队暂停——可恢复 */}
        {queuePaused && <QueuePausedBar onResume={() => void resumePausedQueue()} busyResume={busy} />}
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <DispatchCopy />
        <div ref={endRef} />
        {hasNew && <NewMsgsPill onClick={jumpToBottom} />}
        </div>
      </div>

      {/* 输入卡:全宽两层(textarea 整行 + 工具条),触控目标≥40px。
          水平 padding 下放各层自持(卡只留 py)——工具栏 border-t 通栏
          抵到卡左右缘,不被卡 padding 截断留豁口(用户实报 2026-11-26) */}
      <div className="min-w-0 pt-2">
        {/* 引用 chips 在附件 chips 正上方(§4.3 输入卡图,与 Desktop 同款):
            选中引用攒批,随下一条消息发出;chip 点击回跳文件定位(B5 接线) */}
        <QuoteChips quotes={quotes} onRemove={(q) => setQuotes((qs) => qs.filter((x) => x !== q))} />
        <PendingChips files={pending} onRemove={(f) => setPending((p) => p.filter((x) => x !== f))} />
        <div
          className={
            "relative rounded-2xl border bg-card py-1.5 focus-within:border-primary/50 transition-colors " +
            (sessionMode === "plan" ? "border-amber-500/60" : "border-input")}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            // 拖放附件入暂存(触屏少见,iPad/分屏可用;与桌面同口)
            e.preventDefault()
            stageFromDataTransfer(e.dataTransfer)
          }}
        >
          <InputResizeBar
            textareaRef={inputRef}
            baseH={inputBaseH}
            onBase={(h) => {
              setInputBaseH(h)
              persistBaseHeight(h)
            }}
          />
        <div className="flex items-end gap-1 pl-2 pr-1.5">
          {cmdOpen && cmdMatches.length > 0 && (
            <CmdPanel
              matches={cmdMatches}
              idx={cmdIdx}
              onPick={(c) => setInput(`${cmdPrefix(c)}${c.name} `)}
            />
          )}
          <textarea
            ref={inputRef}
            className="max-h-40 min-h-9 flex-1 resize-none bg-transparent px-1 py-2 text-[15px] outline-none"
            placeholder={lock.locked ? lock.reason : sessionMode === "plan"
              ? "方案模式:只出方案,批准后才动手…"
              : sessionMode === "bypass"
                ? "全放权模式:零询问自动执行…"
                : "给云端智能体派个活"}
            rows={1}
            value={input}
            onChange={handleInputChange}
            onPaste={handleInputPaste}
            onKeyDown={handleInputKeyDown}
            disabled={lock.locked}
          />
        </div>
        <div className="mt-1 flex min-w-0 flex-nowrap items-center gap-0.5 overflow-hidden border-t border-foreground/15 pl-2 pr-1.5 pt-1.5">
          {/* 一行锁定:发送钮不许被挤下坠;超宽由收缩链消化,绝不穿卡(实拍
              2026-11-26:发送钮穿透卡片右缘)。策略——保底件 shrink-0(+/指令/
              发送),模型钮瘦身纯图标,中间空隙 flex-1 可被吃掉;整行
              overflow-hidden 兜底(用户定调 2026-11-26:上下文移项目区右端,
              此区只留模型图标 + 发送)。 */}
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
            title={lock.locked ? `${lock.reason}(无法上传附件)` : "上传附件"}
            disabled={lock.locked}
            aria-label="上传附件"
            onClick={() => fileInputRef.current?.click()}
            className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
          >
            <Plus className="size-4.5" strokeWidth={2.25} />
          </button>
          {/* 指令面板入口:点按插斜杠(移动端无键盘) */}
          <button
            title="指令面板(/)"
            aria-label="指令面板"
            onClick={openCmdPanel}
            className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-primary"
          >
            <SquareSlash className="size-4.5" strokeWidth={1.75} />
          </button>
          {/* 会话三模式徽标(CC 原生同款,≈通义「自动审批」位;点按循环切换) */}
          <button
            type="button"
            title={sessionMode === "plan"
              ? "方案模式:每轮先出方案,批准后才动手"
              : sessionMode === "bypass"
                ? "全放权模式:零询问全自动"
                : "自动模式:直接干活,边干边汇报"}
            onClick={() => void cycleMode()}
            className={
              "flex h-8 min-w-0 shrink items-center gap-1 rounded-full px-2.5 text-[11px] font-medium transition-colors " +
              (sessionMode === "plan"
                ? "bg-accent/20 text-amber-600 ring-1 ring-accent/50 dark:text-amber-400"
                : sessionMode === "bypass"
                  ? "bg-red-500/15 text-red-600 ring-1 ring-red-500/40 dark:text-red-400"
                  : planActive
                    ? "bg-accent/15 text-accent-foreground"
                    : "text-muted-foreground/70 active:text-foreground")
            }
          >
            {sessionMode === "plan"
              ? "📋 方案"
              : sessionMode === "bypass" ? "⚡ 全放权" : "💬 自动"}
          </button>
          <span className="min-w-0 flex-1" />
          {/* 模型切换:纯图标(用户定调 2026-11-26),菜单走底部 sheet——
              工具栏 overflow-hidden 裁 absolute 弹层,向上弹在手机上不可见 */}
          <button
            title={session?.model_alias ? `模型:${session.model_alias}` : "切换会话模型"}
            aria-label="会话模型"
            disabled={!session}
            onFocus={refreshModels}
            onClick={() => {
              refreshModels()
              setModelSheet(true)
            }}
            className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground disabled:opacity-40"
          >
            <Zap className="size-4.5" strokeWidth={1.75} />
          </button>
          {/* Interrupt & send(2026-12-06):busy 且有输入才出(触屏误触面
              考量:图标+短文案,红色系=破坏性);与「排队(Enter)」「停止」三分 */}
          {busy && input.trim() && (
            <button
              title="打断并发送:放弃当前工作,立即执行这条(上下文保留)"
              aria-label="打断并发送"
              onClick={() => void send(undefined, { interrupt: true })}
              className="flex size-11 shrink-0 items-center justify-center rounded-full border border-destructive/50 text-destructive transition-colors active:bg-destructive active:text-destructive-foreground active:scale-95"
            >
              <FastForward className="size-4.5" strokeWidth={2} />
            </button>
          )}
          {/* 主按钮合一(2026-11-26):空闲=发送(↑)/ busy=停止(■),任何时刻只有一个;
              busy 时排队发送走 Enter;按钮态只看 busy 不看输入内容(防误触歧义) */}
          <button
            title={busy ? "强制停止任务" : "发送"}
            aria-label={busy ? "强制停止任务" : "发送"}
            disabled={sendButtonDisabled(lock, busy)}
            onClick={() => (busy ? void killRunning() : void send())}
            className={cn(
              "flex size-11 shrink-0 items-center justify-center rounded-full transition-colors",
              busy
                ? "border border-destructive/60 text-destructive active:bg-destructive active:text-destructive-foreground active:scale-95"
                : input.trim()
                  ? "bg-primary text-primary-foreground active:opacity-90"
                  : "bg-muted text-muted-foreground"
            )}
          >
            {busy ? (
              <Square className="size-3.5 animate-pulse fill-current" />
            ) : (
              <ArrowUp className="size-4.5" strokeWidth={2.25} />
            )}
          </button>
        </div>
        </div>
        {/* 项目上下文区(2026-11-26,与 Desktop 同款;快切形态为底部 sheet) */}
        <div className="mt-1.5"><MachineLockBanner machine={project?.machine} /></div>
        <div className="mt-1.5 flex items-center gap-2 px-1 text-[11px]">
          <button
            title="切换项目"
            aria-label="切换项目"
            onClick={() => setProjSheet(true)}
            className="flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-2.5 py-1.5 text-[11px] font-semibold text-primary-foreground shadow-sm transition-colors active:opacity-90"
          >
            <Menu className="size-3.5 opacity-80" strokeWidth={2} />
            <span className="max-w-32 truncate">{project?.name ?? "…"}</span>
          </button>
          <MachineBadge machine={project?.machine} />
          <span className="min-w-0 truncate text-muted-foreground" title={project?.cwd ?? ""}>
            <span className="font-medium text-foreground/70">{session?.title || "新对话"}</span>线
            <span className="mx-1 text-muted-foreground/40">·</span>
            {cwdTail(project?.cwd)}
          </span>
          <span
            className="ml-auto shrink-0 tabular-nums text-muted-foreground/80"
            title={`会话线 ${sessions.length} 条`}
          >
            ⌸ {sessions.length}
          </span>
          {/* 上下文构成(用户定调 2026-11-26:输入卡下方、发送按钮正下方
              那行的最右端):此处无 overflow-hidden,absolute 弹卡不被裁,
              右对齐防溢出屏缘 */}
          {!lock.remote && ctxUsage && ctxUsage.requests > 0 && (
            <div ref={ctxMenuRef} className="relative shrink-0">
              {ctxMenu && <CtxPopup usage={ctxUsage} align="right" />}
              <button
                title="上下文构成"
                aria-label="上下文构成"
                onClick={() => setCtxMenu((v) => !v)}
                className="ml-1 flex shrink-0 items-center gap-1 rounded-full px-1.5 py-1 text-[11px] tabular-nums text-muted-foreground transition-colors active:bg-muted"
              >
                <CtxGauge usage={ctxUsage} />
                <CtxNum usage={ctxUsage} />
                <ChevronDown className="size-3" strokeWidth={2} />
              </button>
            </div>
          )}
        </div>
      </div>

      {/* 项目快切:左侧半屏抽屉(2026-12-12 学千问办公——46vw 覆盖、主内容露一半、
          右缘大圆角)。结构三段:平台摘要区 / 项目列表(主体滚动) / 底部动作区 */}
      <Sheet open={projSheet} onClose={() => setProjSheet(false)} label="切换项目" side="left">
        <div className="flex items-center gap-2.5 px-4 pb-3 pt-[max(1rem,env(safe-area-inset-top))]">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-primary text-[13px] font-bold text-primary-foreground shadow-sm">
            OG
          </span>
          <span className="min-w-0">
            <span className="block text-[13px] font-semibold leading-tight">open-go-work</span>
            <span className="block truncate text-[10.5px] leading-tight text-muted-foreground">
              {project?.name ?? "…"} · {projects.length} 个项目
            </span>
          </span>
        </div>
        <p className="px-4 pb-1 text-[10px] tracking-widest text-muted-foreground/70">项目</p>
        <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-2">
          {projects.map((p) => (
            <button
              key={p.id}
              onClick={() => {
                pickProject(p.id)
                setProjSheet(false)
              }}
              className={cn(
                "flex min-h-11 w-full flex-col justify-center gap-0.5 rounded-lg px-3 py-1.5 text-left transition-colors",
                p.id === projectId ? "bg-primary/10" : "active:bg-muted",
              )}
            >
              <span className="flex w-full items-center gap-2">
                <FolderOpen
                  className={cn("size-4 shrink-0", p.id === projectId && "text-primary")}
                  strokeWidth={1.75}
                />
                <span className={cn(
                  "min-w-0 flex-1 truncate text-[13.5px]",
                  p.id === projectId && "font-medium text-primary",
                )}>{p.name}</span>
                {p.id === projectId && (
                  <span className="shrink-0 rounded-full border border-primary/30 px-1.5 py-px text-[9.5px] text-primary">当前</span>
                )}
                <button
                  onClick={(e) => {
                    e.stopPropagation()
                    void delProject(p)
                  }}
                  aria-label={`删除项目 ${p.name}`}
                  className="shrink-0 rounded p-1.5 text-muted-foreground/60 active:bg-muted active:text-destructive"
                >
                  <Trash2 className="size-3.5" strokeWidth={1.75} />
                </button>
              </span>
              {p.machine && p.machine.kind !== "server" && (
                <span className="pl-6"><MachineBadge machine={p.machine} /></span>
              )}
            </button>
          ))}
        </div>
        <div className="mt-auto space-y-1 border-t border-border px-2.5 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2">
          <button
            onClick={() => {
              setProjSheet(false)
              workbench.openNewProject()
            }}
            className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 text-[13px] font-medium text-primary active:bg-primary/10"
          >
            <Plus className="size-4 shrink-0" strokeWidth={2.25} />
            新建项目
          </button>
          <button
            onClick={() => {
              setProjSheet(false)
              navigate("/settings")
            }}
            className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 text-[13px] text-muted-foreground active:bg-muted active:text-foreground"
          >
            <Settings className="size-4 shrink-0" strokeWidth={1.75} />
            管理与设置
          </button>
        </div>
      </Sheet>

      {/* 模型切换 sheet:底部上拉(与项目快切同形态);工具栏 overflow-hidden
          裁 absolute 弹层的替代方案,列表与 Desktop ModelMenuList 同源语义 */}
      <Sheet open={modelSheet} onClose={() => setModelSheet(false)} label="切换模型"
        className="rounded-t-2xl pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2">
        <div className="mx-auto mb-1 h-1 w-10 rounded-full bg-muted" />
        <p className="px-4 pb-1 text-[10px] tracking-widest text-muted-foreground/70">切换模型</p>
        <div className="max-h-[50dvh] overflow-y-auto px-2 pb-1">
          <button
            onClick={() => {
              void changeModel("")
              setModelSheet(false)
            }}
            className={cn(
              "flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-[14px] transition-colors",
              !session?.model_alias ? "bg-primary/10 text-primary" : "active:bg-muted"
            )}
          >
            <Zap className="size-4 shrink-0" strokeWidth={1.75} />
            <span className="min-w-0 flex-1 truncate text-left">默认模型</span>
            <span className="shrink-0 text-[10px] text-muted-foreground">{modelChoices.defaultHint}</span>
            {!session?.model_alias && <CheckCircle2 className="size-4 shrink-0" />}
          </button>
          {modelChoices.aliases.map((alias) => (
            <button
              key={alias}
              onClick={() => {
                void changeModel(alias)
                setModelSheet(false)
              }}
              className={cn(
                "flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-[14px] transition-colors",
                session?.model_alias === alias ? "bg-primary/10 text-primary" : "active:bg-muted"
              )}
            >
              <Zap className="size-4 shrink-0" strokeWidth={1.75} />
              <span className="min-w-0 flex-1 truncate text-left">{alias}</span>
              {session?.model_alias === alias && <CheckCircle2 className="size-4 shrink-0" />}
            </button>
          ))}
        </div>
      </Sheet>

      {/* 全屏会话列表(替代桌面左树):项目分组 > 会话线,点按即切 */}
      {/* 会话侧栏:左侧半屏抽屉(2026-12-12 学千问办公,原全屏覆盖层改造;
          内容不动——项目折叠树 + 会话列表 + 最近 + 新建项目) */}
      <Sheet open={sesOpen} onClose={() => setSesOpen(false)} label="项目与会话" side="left">
          <div className="flex items-center gap-2 px-3 pb-1 pt-[max(0.75rem,env(safe-area-inset-top))]">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary text-[10px] font-bold text-primary-foreground shadow-sm">
              OG
            </span>
            <div className="min-w-0 flex-1 text-[11px] font-medium text-muted-foreground">项目与会话</div>
            <button
              title="关闭"
              aria-label="关闭会话列表"
              onClick={() => setSesOpen(false)}
              className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors active:bg-muted active:text-foreground"
            >
              <X className="size-4.5" strokeWidth={2} />
            </button>
          </div>
          <div className="px-2 pt-2">
            <button
              onClick={() => {
                setSesOpen(false)
                void newSession()
              }}
              disabled={projectId == null}
              className="flex h-10 w-full items-center justify-center gap-1.5 rounded-md border border-border text-[13px] font-medium text-foreground/80 transition-colors active:border-primary/40 active:text-primary disabled:opacity-40"
            >
              <Plus className="size-3.5" strokeWidth={2} /> 新建聊天
            </button>
          </div>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
            {projects.map((p) => {
              const list = sessionsMap[p.id] ?? []
              const isCur = projectId === p.id
              // 折叠归用户控制(当前项目不再强制展开)
              const open = !collapsed[p.id]
              return (
                <div key={p.id}>
                  <div className="flex items-center">
                  <button
                    onClick={() => toggleProject(p.id)}
                    className="flex min-w-0 flex-1 items-center gap-1.5 rounded px-1 py-2 text-left text-xs transition-colors active:bg-muted"
                  >
                    <ChevronDown
                      className={cn(
                        "size-3.5 shrink-0 text-muted-foreground/50 transition-transform duration-200",
                        !open && "-rotate-90"
                      )}
                    />
                    <span className={cn("min-w-0 flex-1 truncate", isCur ? "font-medium text-foreground" : "text-muted-foreground")}>
                      {p.name}
                    </span>
                    <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/50">
                      {list.length}
                    </span>
                  </button>
                  <button
                    title="项目详情"
                    aria-label={`项目详情 ${p.name}`}
                    onClick={() => {
                      setSesOpen(false)
                      workbench.openDetail(p.id)
                    }}
                    className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground/50 transition-colors active:bg-muted active:text-foreground"
                  >
                    <FolderCog className="size-4" strokeWidth={1.75} />
                  </button>
                  </div>
                  {open && (
                    <div className="mt-0.5 space-y-0.5">
                      {list.map((s) => (
                        <div
                          key={s.id}
                          className={cn(
                            "flex w-full items-center gap-1 rounded-lg px-2.5 py-2.5 text-left text-[13px] transition-colors",
                            sessionId === s.id
                              ? "bg-primary/10 font-medium text-primary"
                              : "text-foreground/75 active:bg-muted/60"
                          )}
                        >
                          {renaming === s.id ? (
                            <input
                              autoFocus
                              defaultValue={s.title}
                              maxLength={64}
                              className="min-w-0 flex-1 rounded border border-input bg-background px-1.5 py-1 text-[13px] outline-none focus:border-primary/50"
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
                                onClick={() => pickAndClose(s)}
                                className="flex min-w-0 flex-1 items-center gap-2 py-1"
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
                              {/* 行内操作:桌面 hover 显隐,移动常显(点按语义) */}
                              <button
                                title="重命名"
                                aria-label="重命名"
                                onClick={() => setRenaming(s.id)}
                                className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground/50 transition-colors active:bg-muted active:text-foreground"
                              >
                                <Pencil className="size-3.5" strokeWidth={1.75} />
                              </button>
                              <button
                                title="删除会话"
                                aria-label="删除会话"
                                onClick={() => void removeSession(s)}
                                className="flex size-10 shrink-0 items-center justify-center rounded-full text-muted-foreground/50 transition-colors active:bg-destructive/10 active:text-destructive"
                              >
                                <Trash2 className="size-3.5" strokeWidth={1.75} />
                              </button>
                            </>
                          )}
                        </div>
                      ))}
                      {list.length === 0 && (
                        <p className="px-2.5 py-2 text-[11px] text-muted-foreground/60">无会话</p>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
          {workbench.recent.length > 0 && (
            <div className="px-3 pb-2 pt-1">
              <h2 className="pb-1 text-[11px] font-medium text-muted-foreground">最近</h2>
              {workbench.recent.map((r) => (
                <button
                  key={r.sid}
                  onClick={() => {
                    setSesOpen(false)
                    workbench.openRecent(r)
                  }}
                  className="flex w-full items-center gap-2 truncate rounded-lg px-2 py-2 text-left text-[13px] text-foreground/75 transition-colors active:bg-muted/60"
                >
                  <span className="size-1 shrink-0 rounded-full bg-primary/40" />
                  <span className="truncate">{r.title || "未命名"}</span>
                </button>
              ))}
            </div>
          )}
          <div className="border-t border-border px-3 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-2">
            <NewProjectCard senders={senders} variant="sheet" />
          </div>
      </Sheet>

      {filesOpen && (
        <FilePanel
          key={project?.id ?? "none"}
          source={projectFileSource}
          onClose={closeFiles}
          pendingOpen={pendingOpen}
          pendingDiff={pendingDiff}
        />
      )}
    </div>
  )
}
