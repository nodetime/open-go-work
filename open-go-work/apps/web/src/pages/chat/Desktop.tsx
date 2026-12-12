/** 项目工作台桌面版(≥768px),IA 三定稿(2026-11-23):双栏——左会话树
 *  (项目分组,归属「项目」一级 tab 的二级内容,Codex 形态)+ 主区(聊天/
 *  项目详情态)。树组件同时存在于全局左栏的版本已回退(原 ProjectTree 组件
 *  保留供移动端抽屉复用路径)。逻辑全在 @/hooks/useChat,此处只渲染。 */
import { MachineBadge, MachineLockBanner } from "@/components/MachineBadge"
import { projectLock, REMOTE_UNSUPPORTED_TEXT, sendButtonDisabled } from "@/lib/machines"
import { toast } from "sonner"
import { Activity, ArrowUp, ChevronDown, FolderOpen, PanelRight, Plus, Square, SquareSlash, Zap } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { AnimatePresence, motion } from "motion/react"
import type { WorkbenchSlot } from "./workbench"
import { FilePanel } from "@/pages/FilePanel"
import { ApprovalCard } from "@/components/ApprovalCard"
import { persistBaseHeight } from "@/lib/inputResize"
import { cn } from "@/lib/utils"
import { useSessionResources } from "@/hooks/useSessionResources"
import { cmdPrefix, type ChatView } from "@/hooks/useChat"
import { relToProject } from "@/lib/turnChanges"
import type { Turn } from "@/lib/turns"
import { MessageRail } from "./MessageRail"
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
  ModelMenuList,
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

export function Desktop({ chat, workbench }: { chat: ChatView; workbench: WorkbenchSlot }) {
  const {
    copyAnchor, sessionId,
    project, projectId, setProjectId, sessions, sessionsMap, setSessionId,
    session, ccLink, copiedAnchor, filesOpen, setFilesOpen,
    scrollRef, handleScroll, loadingEarlier, turns, planAction, rewindTo,
    busy, imTask, error, hasNew, jumpToBottom, endRef,
    queuePaused, resumePausedQueue,
    pending, setPending, input, setInput, cmdOpen, cmdMatches, cmdIdx,
    quotes, setQuotes,
    inputRef, handleInputChange, handleInputPaste,
    handleInputKeyDown, sessionMode, cycleMode, planActive, inputBaseH, setInputBaseH,
    modelMenu, setModelMenu, modelMenuRef, refreshModels, changeModel, modelChoices,
    ctxUsage, ctxMenu, setCtxMenu, ctxMenuRef,
    fileInputRef, stageFiles, stageFromDataTransfer, killRunning, send, followUp, refill,
    openCmdPanel, typeCommand, projectFileSource,
  } = chat

  const [projMenu, setProjMenu] = useState(false)
  const lock = projectLock(project?.machine)
  // 项目空间文件拖到输入卡上(引用落点):dragover 高亮,drop 转 chip
  const [fileDragOver, setFileDragOver] = useState(false)
  // 事件桥接线(B5,§5.2):消息流 file:line 链接 / 引用 chip 广播
  // ogw:open-file → 开文件面板 + 目标暂存下传(FilePanel 挂载后 openAt
  // 跳转)。必须在页面级监听再以 props 下传——面板是 filesOpen 条件挂载,
  // 事件派发时面板可能还没挂,面板内监听会错过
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
  // 每轮更改右键(ogw:open-diff):绝对路径换算项目相对(在项目外=纯 diff 视图),
  // 拉开侧栏落 diff 大视图。cwd 变化(切项目)要跟着换算,入 deps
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
  /** 快切项目(输入条项目区):切项目 + 落到该项目当前/首条会话线;
   *  无线则置空——发消息即新建线。 */
  const pickProject = (pid: number) => {
    if (pid === projectId) return
    setProjectId(pid)
    const lines = sessionsMap[pid] ?? []
    setSessionId(lines.find((s) => s.is_current)?.id ?? lines[0]?.id ?? null)
  }

  const { data: resData, summary: resSummary, open: resOpen, setOpen: resSetOpen } = useSessionResources(sessionId)

  // 「执行中」同一时刻只画一处:列表里有进行中的轮,就把执行行(计时+任务提示)
  // 画进那个气泡;没有(老式转录会话)才退回列表末尾的独立执行行。
  // 排队中的轮不挂执行行:合并成一条排队提示,画在最后一条排队消息后面
  const liveSlot = busy ? <ExecIndicator busy={busy} imTask={imTask} /> : undefined
  const executing = turns.some((t) => t.executing)
  const statusCtx = {
    live: liveSlot,
    queuedIdx: turns.flatMap((t, i) => (t.queued ? [i] : [])),
    executing,
  }

  /** 空态延迟出镜(2026-12-11 体验):切会话瞬间 turns 被清空再填充,
   *  空屏 <300ms 是加载而非真空——工牌(EmptyHero)等一拍再出,消灭高频
   *  路径上「工牌闪一下又跳走」的刺眼感 */
  const [emptyReady, setEmptyReady] = useState(true)
  useEffect(() => {
    if (turns.length > 0) return setEmptyReady(true)
    setEmptyReady(false)
    const t = window.setTimeout(() => setEmptyReady(true), 300)
    return () => window.clearTimeout(t)
  }, [sessionId, turns.length])

  /** 尾部追加进场动画(2026-12-11 体验升级):只标「新长出来的尾部行」——
   *  i 达到上次渲染长度 且 turnNo 大于上次尾号(前插的历史行 turnNo 更小,
   *  不误播);乐观临时块 turnNo 空,只看长度。虚拟化路径恒不标(行回收
   *  再挂载会重播 CSS animation)。切会话首填不播(ref 归零)。 */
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

  /** 单轮行渲染:短会话全渲染与长会话虚拟化共用同一份 JSX(跨天分隔/
   *  气泡/live 插槽),两条路径行为不分叉 */
  const renderTurn = (t: Turn, i: number, enter = false) => {
    // 跨天出日期分隔(方案 A):与上一条消息的本地日期比,变化即插线
    const day = turnDayKey(t.at)
    const prevDay = i > 0 ? turnDayKey(turns[i - 1].at) : null
    return (
      // 外层挂序号锚点:目录轨按 data-turn-idx 找到气泡并滚到顶沿
      // (虚拟化下未挂载行由 VirtualTurns 的 ogw:jump-turn 兜底)
      <div
        key={t.turnNo != null ? `${t.role[0]}${t.turnNo}` : i}
        data-turn-idx={i}
        className={cn("scroll-mt-5", enter && "anim-fade-up")}
      >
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
    <div className="flex h-dvh">

      {workbench.detailPid != null && workbench.detailNode ? (
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center gap-2 border-b border-border pb-2">
            <button
              title="返回会话"
              onClick={workbench.closeDetail}
              className="flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <ChevronDown className="size-4 rotate-90" strokeWidth={1.75} />
            </button>
            <div className="min-w-0 flex-1 truncate text-sm">
              <span className="text-muted-foreground/70">项目详情</span>
              <span className="mx-1.5 text-muted-foreground/40">/</span>
              <span className="font-medium">
                {chat.projects.find((x) => x.id === workbench.detailPid)?.name ?? "…"}
              </span>
            </div>
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto pt-2 pb-5">
            <div className="mx-auto w-full max-w-3xl px-2 pb-4">{workbench.detailNode}</div>
          </div>
        </div>
      ) : (
        <>
      <div className="flex min-w-0 flex-1 flex-col">
      <header className="border-b border-border py-1 pb-1.5">
        {/* 瘦身条(23:54 拍板):项目/会话名撤下(左栏树已可辨),只留
            会话锚 id+命脉点——高度压到一行,对话区上移 */}
        <div className="flex items-center gap-2">
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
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
                  className="cursor-copy font-mono text-[10px] text-muted-foreground/70"
                  title={`${session.cc_session_id}(双击复制)`}
                  onDoubleClick={() => void copyAnchor(session.cc_session_id!)}
                >
                  {copiedAnchor === session.cc_session_id ? "✓ 已复制" : session.cc_session_id.slice(0, 8)}
                </span>
              </>
            )}
          </div>
          {sessionId != null && (
            <div className="relative shrink-0">
              {resOpen && (
                <div className="anim-fade-up absolute right-0 top-full z-10 mt-2">
                  <ResPanel data={resData ?? { active: false, last: null }} />
                </div>
              )}
              <button
                title="会话资源(CPU/内存)"
                aria-label="会话资源"
                onClick={() => resSetOpen((v) => !v)}
                className="flex h-8 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] tabular-nums text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <Activity className="size-3.5" strokeWidth={1.75} />
                {resSummary ?? "—"}
              </button>
            </div>
          )}
          {/* 模型入口统一收进输入框右下角(⚡当前档 ▾);此处只留文件面板钮 */}
          <button
            title="项目工作区文件"
            onClick={() => (filesOpen ? closeFiles() : setFilesOpen(true))}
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
      </header>

      {/* 相对定位外壳:滚动容器铺满,消息目录轨浮在它右缘(不随内容滚动) */}
      <div className="relative min-h-0 min-w-0 flex-1">
      {/* 消息区隐藏原生滚动条(scrollbar-none,与文件页同款):滚动照常(滚轮/触控板/
          键盘/触摸),纵向位置改由右侧消息目录轨指示;轨道随之贴到最右缘 */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="scrollbar-none h-full overflow-y-auto pt-2 pb-2"
      >
        {/* 消息列限宽居中:长文档最佳行宽 */}
        <div className="mx-auto w-full max-w-3xl space-y-4 px-2 pb-1">
        {/* feed 流:按钮退役,触顶自动加载;这里只留进行中指示 */}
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
            keyPrefix={`d${sessionId ?? 0}`}
            renderRow={renderTurn}
          />
        ) : (
          turns.map((t, i) => renderTurn(t, i, enterFor(t, i)))
        )}
        {busy && !executing && statusCtx.queuedIdx.length === 0 && (
          <ExecIndicator busy={busy} imTask={imTask} />
        )}
        {/* AI 向你决策的卡(计划审批/提问/放行)嵌在消息流里:
            它本就是对话的一环——AI 问→你答;空队列不出场 */}
        <ApprovalCard sessionId={session?.cc_session_id ?? null} />
        {/* P1 失败闸门黄条(12-05 审计接线):上一轮失败,排队暂停——可恢复 */}
        {queuePaused && <QueuePausedBar onResume={() => void resumePausedQueue()} busyResume={busy} />}
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <DispatchCopy />
        <div ref={endRef} />
        {hasNew && <NewMsgsPill onClick={jumpToBottom} />}
        </div>
      </div>
      <MessageRail turns={turns} scrollRef={scrollRef} />
      </div>

      <div className="min-w-0 pt-2">
        <div className="mx-auto w-full max-w-3xl">
        {/* 引用 chips 在附件 chips 正上方(§4.3 输入卡图):选中引用攒批,
            随下一条消息发出;chip 点击回跳文件定位(监听接线在 B5) */}
        <QuoteChips quotes={quotes} onRemove={(q) => setQuotes((qs) => qs.filter((x) => x !== q))} />
        <PendingChips files={pending} onRemove={(f) => setPending((p) => p.filter((x) => x !== f))} />
        {/* 输入卡片分两层(学 Claude app):层1 textarea 独占整行,层2 工具条左右分区。
            水平 padding 下放各层自持(卡只留 py)——工具栏 border-t 才能
            通栏抵到卡左右缘,不被卡 padding 截断留豁口(用户实报 2026-11-26) */}
        <div
          className={
            "relative rounded-2xl border bg-card py-1.5 focus-within:border-primary/50 transition-colors " +
            (fileDragOver ? "border-primary bg-primary/5"
             : sessionMode === "plan" ? "border-amber-500/60" : "border-input")}
          onDragOver={(e) => {
            e.preventDefault()
            if (e.dataTransfer.types.includes("application/x-ogw-file-paths")) {
              e.dataTransfer.dropEffect = "copy"
              setFileDragOver(true)
            }
          }}
          onDragLeave={() => setFileDragOver(false)}
          onDrop={(e) => {
            e.preventDefault()
            setFileDragOver(false)
            // 项目空间拖入(ogw MIME)优先:转引用 chip(CC 自己 Read/LS,精准
            // 提示词);否则是本地系统文件,走原有上传路径。元素兼容两种形态:
            // 旧版纯 string(文件)与新版 {path, dir}(目录引用语义不同)
            const raw = e.dataTransfer.getData("application/x-ogw-file-paths")
            let handled = false
            if (raw) {
              try {
                const items = JSON.parse(raw)
                const norm = Array.isArray(items)
                  ? items.map((x) =>
                      typeof x === "string" ? { path: x, dir: false }
                      : x && typeof x === "object" && typeof x.path === "string"
                        ? { path: x.path, dir: x.dir === true }
                        : null)
                  : null
                if (norm != null && norm.every((x) => x != null)) {
                  setQuotes((qs) => [
                    ...qs,
                    ...norm
                      .filter((x) => !qs.some((q) => q.path === x!.path && q.variant === (x!.dir ? "dir" : "file")))
                      .map((x) => ({ path: x!.path, from: 0, to: 0, text: "",
                                     variant: (x!.dir ? "dir" : "file") as "dir" | "file" })),
                  ])
                  handled = true
                }
              } catch { /* 坏负载当没拖,落回上传路径 */}
            }
            if (!handled) stageFromDataTransfer(e.dataTransfer)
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
          {/* 指令按钮:/ 显式入口,键盘党直接打 /;面板浮层贴输入卡上缘 */}
          {cmdOpen && cmdMatches.length > 0 && (
            <CmdPanel
              matches={cmdMatches}
              idx={cmdIdx}
              onPick={(c) => setInput(`${cmdPrefix(c)}${c.name} `)}
            />
          )}
          <textarea
            ref={inputRef}
            className="max-h-72 min-h-24 flex-1 resize-none bg-transparent px-1 py-2 text-[15px] outline-none"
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
        <div className="mt-1 flex items-center gap-1 border-t border-foreground/15 pl-2 pr-1.5 pt-1.5">
          {/* 工具栏重排(2026-11-26,通义式):+ 上传居最左,模型/上下文归右
              与发送同侧——附加功能靠左,核心操作(模型+发送)靠右 */}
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
            onClick={() => fileInputRef.current?.click()}
            className="flex size-9 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Plus className="size-4" strokeWidth={2.25} />
          </button>
          {/* 指令面板入口:键盘党直接打 / */}
          <button
            title="指令面板(/)"
            onClick={openCmdPanel}
            className="flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-primary"
          >
            <SquareSlash className="size-4" strokeWidth={1.75} />
          </button>
          {/* 会话三模式徽标(CC 原生 Shift+Tab 同款,≈通义「自动审批」位):
              点击或 Shift+Tab 循环 自动→方案→全放权;方案流进行中也亮起 */}
          <button
            type="button"
            title={sessionMode === "plan"
              ? "方案模式:每轮先出方案,批准后才动手(Shift+Tab 切换)"
              : sessionMode === "bypass"
                ? "全放权模式:零询问全自动(Shift+Tab 切换)"
                : "自动模式:直接干活,边干边汇报(Shift+Tab 切换)"}
            onClick={() => void cycleMode()}
            className={
              "flex h-7 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] font-medium transition-colors " +
              (sessionMode === "plan"
                ? "bg-accent/20 text-amber-600 ring-1 ring-accent/50 dark:text-amber-400"
                : sessionMode === "bypass"
                  ? "bg-red-500/15 text-red-600 ring-1 ring-red-500/40 dark:text-red-400"
                  : planActive
                    ? "bg-accent/15 text-accent-foreground"
                    : "text-muted-foreground/70 hover:text-foreground")
            }
          >
            {sessionMode === "plan"
              ? "📋 方案"
              : sessionMode === "bypass" ? "⚡ 全放权" : "💬 自动"}
          </button>
          <span className="ml-auto" />
          {/* 模型切换(学 Claude app「⚡快速 ▾」):图标+当前档名,点开向上弹菜单 */}
          <div ref={modelMenuRef} className="relative shrink-0">
            {modelMenu && (
              <ModelMenuList
                aliases={modelChoices.aliases}
                defaultHint={modelChoices.defaultHint}
                current={session?.model_alias}
                onPick={(alias) => {
                  void changeModel(alias)
                  setModelMenu(false)
                }}
              />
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
          {!lock.remote && ctxUsage && ctxUsage.requests > 0 && (
            <div ref={ctxMenuRef} className="relative shrink-0">
              {ctxMenu && <CtxPopup usage={ctxUsage} />}
              <button
                title="上下文构成"
                aria-label="上下文构成"
                onClick={() => setCtxMenu((v) => !v)}
                className="flex h-9 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] tabular-nums text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <CtxGauge usage={ctxUsage} />
                <CtxNum usage={ctxUsage} />
                <ChevronDown className="size-3" strokeWidth={2} />
              </button>
            </div>
          )}
          {/* Interrupt & send(2026-12-06,学 Orca #55298 的诚实分层):busy
              且有输入才出——打断转向是破坏性动作(当前工作被放弃),入口
              显式+图标带电,与「排队发送(Enter)」和「停止」三者语义分明 */}
          {busy && input.trim() && (
            <button
              title="打断并发送:放弃当前工作,立即执行这条(对话上下文保留)"
              aria-label="打断并发送"
              onClick={() => void send(undefined, { interrupt: true })}
              className="flex h-9 shrink-0 items-center gap-1 rounded-full border border-destructive/50 px-2.5 text-[11px] font-medium text-destructive transition-colors hover:bg-destructive hover:text-destructive-foreground active:scale-95"
            >
              <Zap className="size-3.5" strokeWidth={2.25} />
              打断并发送
            </button>
          )}
          {/* 主按钮合一(2026-11-26):空闲=发送(↑)/ busy=停止(■)——输入条任何
              时刻只有一个主按钮;busy 时排队发送走 Enter(提示行明示)。
              按钮态只看 busy,不看输入框内容,杜绝"看着像发送点了却是停止"的歧义 */}
          <button
            title={busy ? "强制停止任务" : "发送"}
            aria-label={busy ? "强制停止任务" : "发送"}
            disabled={sendButtonDisabled(lock, busy)}
            onClick={() => (busy ? void killRunning() : void send())}
            className={cn(
              "flex size-9 shrink-0 items-center justify-center rounded-full transition-colors",
              busy
                ? "border border-destructive/60 text-destructive hover:bg-destructive hover:text-destructive-foreground active:scale-95"
                : input.trim()
                  ? "bg-primary text-primary-foreground hover:opacity-90"
                  : "bg-muted text-muted-foreground"
            )}
          >
            {busy ? (
              <Square className="size-3.5 animate-pulse fill-current" />
            ) : (
              <ArrowUp className="size-4" strokeWidth={2.25} />
            )}
          </button>
        </div>
        </div>
        {/* 项目上下文区(2026-11-26,抄通义「机器+项目」位;单机只留项目维):
            输入卡下方独立区域——左胶囊点开快切浮层,中当前会话线+工作区表述,
            右会话线数。切换=切项目+落到该项目当前/首条线(见 pickProject)。 */}
        <div className="mt-1.5"><MachineLockBanner machine={project?.machine} /></div>
        <div className="relative mt-1.5 flex items-center gap-2 px-1 text-[11px]">
          {projMenu && (
            <>
              <div className="fixed inset-0 z-20" onClick={() => setProjMenu(false)} />
              <div className="anim-fade-up absolute bottom-full left-0 z-30 mb-2 w-64 rounded-xl border border-border bg-card p-1.5 shadow-xl">
                <p className="px-2.5 pb-1 pt-1.5 text-[10px] tracking-widest text-muted-foreground/70">切换项目</p>
                {chat.projects.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => {
                      pickProject(p.id)
                      setProjMenu(false)
                    }}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors",
                      p.id === project?.id
                        ? "bg-primary/10 text-primary"
                        : "hover:bg-muted"
                    )}
                  >
                    <FolderOpen className="size-3.5 shrink-0" strokeWidth={1.75} />
                    <span className="min-w-0 flex-1 truncate text-left">{p.name}</span>
                    {p.machine && p.machine.kind !== "server" && <MachineBadge machine={p.machine} />}
                    {p.id === project?.id && (
                      <span className="shrink-0 rounded-full border border-primary/30 px-1.5 py-px text-[10px]">当前</span>
                    )}
                  </button>
                ))}
                <button
                  onClick={() => {
                    setProjMenu(false)
                    workbench.openNewProject()
                  }}
                  className="mt-1 flex w-full items-center gap-2 border-t border-border px-2.5 pb-1.5 pt-2.5 text-[12px] text-muted-foreground transition-colors hover:text-foreground"
                >
                  <Plus className="size-3.5 shrink-0 text-primary" strokeWidth={2.25} />
                  新建项目
                </button>
              </div>
            </>
          )}
          <button
            title="切换项目"
            aria-label="切换项目"
            aria-expanded={projMenu}
            onClick={() => setProjMenu((v) => !v)}
            className={cn(
              "flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-2.5 py-1 text-[11px] font-semibold text-primary-foreground shadow-sm transition-all hover:opacity-90",
              projMenu && "ring-2 ring-red-500/40 ring-offset-1"
            )}
          >
            <span className="font-mono text-[10px] opacity-70">&lt;</span>
            <span className="max-w-36 truncate">{project?.name ?? "…"}</span>
            <ChevronDown className="size-3 opacity-70" strokeWidth={2} />
          </button>
          <MachineBadge machine={project?.machine} />
          <span className="min-w-0 truncate text-muted-foreground" title={project?.cwd ?? ""}>
            <span className="font-medium text-foreground/70">{session?.title || "新对话"}</span>线
            <span className="mx-1.5 text-muted-foreground/40">·</span>
            {cwdTail(project?.cwd)}
          </span>
          <span
            className="ml-auto shrink-0 tabular-nums text-muted-foreground/80"
            title={`会话线 ${sessions.length} 条`}
          >
            ⌸ {sessions.length}
          </span>
        </div>
        <p className="mt-1.5 pr-1 text-right text-[10px] text-muted-foreground/60">
          Enter 发送,Shift+Enter 换行;/ 指令,# 技能点名
        </p>
        </div>
      </div>
      </div>
      {/* 面板开合动画(2026-12-11 体验):内容从右滑入/滑出,关闭有退场;
          宽度 inline style 在内层 aside,拖宽逻辑不受影响 */}
      <AnimatePresence initial={false}>
        {filesOpen && (
          <motion.div
            initial={{ x: 32, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: 32, opacity: 0 }}
            transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            className="flex shrink-0"
          >
            <FilePanel
              key={project?.id ?? "none"}
              source={projectFileSource}
              onClose={closeFiles}
              pendingOpen={pendingOpen}
              pendingDiff={pendingDiff}
            />
          </motion.div>
        )}
      </AnimatePresence>
        </>
      )}
    </div>
  )
}
