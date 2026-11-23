/** 对话页桌面版(≥768px):三栏——左会话树(项目分组)+ 主区(面包屑/
 *  消息流/输入卡)+ FilePanel 抽屉。逻辑全在 @/hooks/useChat,此处只渲染。
 *  移动分支已剥离(归 Mobile.tsx),保留桌面增强:双击复制锚点、hover
 *  行内改名/删除、Enter 发送提示等。 */
import { Activity, ArrowUp, ChevronDown, FolderCog, Gauge, History, PanelRight, Pencil, Plus, Square, SquareSlash, Trash2, Zap } from "lucide-react"
import type { WorkbenchSlot } from "./workbench"
import { FilePanel } from "@/pages/FilePanel"
import { ApprovalCard } from "@/components/ApprovalCard"
import { cn } from "@/lib/utils"
import { fmtTokens } from "@/lib/usageApi"
import { useSessionResources } from "@/hooks/useSessionResources"
import { cmdPrefix, type ChatView } from "@/hooks/useChat"
import {
  CmdPanel,
  CtxPopup,
  DispatchCopy,
  EmptyHero,
  ResPanel,
  ExecIndicator,
  ModelMenuList,
  MTurnBubble,
  NewMsgsPill,
  PendingChips,
} from "./shared"

export function Desktop({ chat, workbench }: { chat: ChatView; workbench: WorkbenchSlot }) {
  const {
    projects, sessionsMap, projectId, setProjectId, collapsed, toggleProject,
    newSession, pickSession, renaming, setRenaming, commitRename, removeSession,
    copyAnchor, sessionId,
    project, session, ccLink, copiedAnchor, filesOpen, setFilesOpen,
    scrollRef, handleScroll, loadingEarlier, turns, planAction, rewindTo,
    busy, busySec, imTask, error, hasNew, jumpToBottom, endRef,
    pending, setPending, input, setInput, cmdOpen, cmdMatches, cmdIdx,
    inputRef, handleInputChange, handleInputPaste,
    handleInputKeyDown, sessionMode, cycleMode, planActive,
    modelMenu, setModelMenu, modelMenuRef, refreshModels, changeModel, enabledModels,
    ctxUsage, ctxMenu, setCtxMenu, ctxMenuRef,
    fileInputRef, stageFiles, stageFromDataTransfer, killRunning, send,
    openCmdPanel, typeCommand, projectFileSource,
  } = chat

  const { data: resData, summary: resSummary, open: resOpen, setOpen: resSetOpen } = useSessionResources(sessionId)

  return (
    <div className="flex h-[calc(100dvh-4.5rem)] gap-4">
      {/* 会话树(新语言):项目分组 > 会话线;锚点/「有历史」字样退场,圆点即状态 */}
      <aside className="flex w-56 shrink-0 flex-col pr-5">
        <div className="flex items-center justify-between px-2 pb-2">
          <div>
            <h2 className="text-xs font-medium text-muted-foreground">会话</h2>
            <p className="text-[10px] leading-tight text-muted-foreground/50">按项目分组</p>
          </div>
          <button
            onClick={() => {
              workbench.closeDetail()
              void newSession()
            }}
            disabled={projectId == null}
            className="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-border px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary disabled:opacity-40"
          >
            <Plus className="size-3" /> 新聊天
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto">
          {projects.map((p) => {
            const list = sessionsMap[p.id] ?? []
            const isCur = projectId === p.id
            const open = isCur || !collapsed[p.id] // 当前项目强制展开
            return (
              <div key={p.id}>
                <div className="group/proj flex items-center">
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
                  <button
                    title="项目详情(技能包/站点/流水)"
                    onClick={() => workbench.openDetail(p.id)}
                    className={cn(
                      "hidden shrink-0 rounded p-0.5 transition-colors group-hover/proj:block",
                      workbench.detailPid === p.id
                        ? "text-primary"
                        : "text-muted-foreground/50 hover:bg-muted hover:text-foreground"
                    )}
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
                                    sessionId === s.id && busy
                                      ? "animate-pulse bg-amber-500"
                                      : sessionId === s.id
                                        ? "bg-primary"
                                        : s.has_history
                                          ? "bg-primary/40"
                                          : "bg-border"
                                  )}
                                  title={sessionId === s.id && busy ? "执行中" : undefined}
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
        {workbench.recent.length > 0 && (
          <div className="mt-3 border-t border-border pt-2">
            <h2 className="flex items-center gap-1 px-2 pb-1 text-xs font-medium text-muted-foreground">
              <History className="size-3" strokeWidth={1.75} /> 最近
            </h2>
            {workbench.recent.map((r) => (
              <button
                key={r.sid}
                onClick={() => workbench.openRecent(r)}
                className="flex w-full items-center gap-2 truncate rounded-lg px-2.5 py-1.5 text-left text-[12px] text-foreground/70 transition-colors hover:bg-muted/60"
              >
                <span className="size-1 shrink-0 rounded-full bg-primary/40" />
                <span className="truncate">{r.title || "未命名"}</span>
              </button>
            ))}
          </div>
        )}
        <div className="mt-3 border-t border-border pt-2">
          <button
            onClick={workbench.toggleCreating}
            className="flex w-full items-center gap-1 rounded-lg px-2.5 py-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
          >
            <Plus className="size-3" /> 新项目
          </button>
          {workbench.newProjectNode && (
            <div className="mt-1 px-1">{workbench.newProjectNode}</div>
          )}
        </div>
      </aside>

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
          <div className="min-h-0 flex-1 overflow-y-auto py-5">
            <div className="mx-auto w-full max-w-3xl px-2 pb-4">{workbench.detailNode}</div>
          </div>
        </div>
      ) : (
        <>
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
                <div className="absolute right-0 top-full z-10 mt-2">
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
      </header>

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 min-w-0 flex-1 overflow-y-auto py-5"
      >
        {/* 消息列限宽居中:长文档最佳行宽 */}
        <div className="mx-auto w-full max-w-3xl space-y-6 px-2 pb-1">
        {/* feed 流:按钮退役,触顶自动加载;这里只留进行中指示 */}
        {loadingEarlier && (
          <div className="mx-auto flex items-center gap-1.5 py-1 text-[11px] text-muted-foreground">
            <span className="size-1.5 animate-pulse rounded-full bg-primary" /> 加载更早…
          </div>
        )}
        {turns.length === 0 && (
          <EmptyHero projectName={project?.name} onSample={typeCommand} />
        )}
        {turns.map((t, i) => (
          <MTurnBubble
            key={t.turnNo != null ? `${t.role[0]}${t.turnNo}` : i}
            turn={t}
            projectId={project?.id}
            onPlanAction={planAction}
            onRewind={rewindTo}
            onFollowUp={(p) => void send(p)}
          />
        ))}
        {busy && <ExecIndicator busySec={busySec} imTask={imTask} />}
        {/* AI 向你决策的卡(计划审批/提问/放行)嵌在消息流里:
            它本就是对话的一环——AI 问→你答;空队列不出场 */}
        <ApprovalCard />
        {error && <p className="text-center text-xs text-destructive">出错了:{error}</p>}
        <DispatchCopy />
        <div ref={endRef} />
        {hasNew && <NewMsgsPill onClick={jumpToBottom} />}
        </div>
      </div>

      <div className="min-w-0 pt-3">
        <div className="mx-auto w-full max-w-3xl">
        <PendingChips files={pending} onRemove={(f) => setPending((p) => p.filter((x) => x !== f))} />
        {/* 输入卡片分两层(学 Claude app):层1 textarea 独占整行,层2 工具条左右分区 */}
        <div
          className={
            "relative rounded-2xl border bg-card p-1.5 pl-2 focus-within:border-primary/50 transition-colors " +
            (sessionMode === "plan" ? "border-amber-500/60" : "border-input")}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            stageFromDataTransfer(e.dataTransfer)
          }}
        >
        <div className="flex items-end gap-1">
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
            placeholder={sessionMode === "plan"
              ? "方案模式:只出方案,批准后才动手…"
              : sessionMode === "bypass"
                ? "全放权模式:零询问自动执行…"
                : "给数字员工派个活"}
            rows={1}
            value={input}
            onChange={handleInputChange}
            onPaste={handleInputPaste}
            onKeyDown={handleInputKeyDown}
          />
        </div>
        <div className="flex items-center gap-1 pt-0.5">
          {/* 指令面板入口:收进工具条(不再独占正文列);键盘党直接打 /  */}
          <button
            title="指令面板(/)"
            onClick={openCmdPanel}
            className="flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-primary"
          >
            <SquareSlash className="size-4" strokeWidth={1.75} />
          </button>
          {/* 会话三模式徽标(CC 原生 Shift+Tab 同款):点击或 Shift+Tab 循环
              自动→方案→全放权;方案流进行中(待批/执行)也亮起 */}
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
                ? "bg-amber-500/20 text-amber-600 ring-1 ring-amber-500/40 dark:text-amber-400"
                : sessionMode === "bypass"
                  ? "bg-red-500/15 text-red-600 ring-1 ring-red-500/40 dark:text-red-400"
                  : planActive
                    ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                    : "text-muted-foreground/70 hover:text-foreground")
            }
          >
            {sessionMode === "plan"
              ? "📋 方案"
              : sessionMode === "bypass" ? "⚡ 全放权" : "💬 自动"}
          </button>
          {/* 模型切换(学 Claude app「⚡快速 ▾」):图标+当前档名,点开向上弹菜单 */}
          <div ref={modelMenuRef} className="relative shrink-0">
            {modelMenu && (
              <ModelMenuList
                models={enabledModels}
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
          {ctxUsage && ctxUsage.requests > 0 && (
            <div ref={ctxMenuRef} className="relative shrink-0">
              {ctxMenu && <CtxPopup usage={ctxUsage} />}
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
          )}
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
            <Plus className="size-4" strokeWidth={2.25} />
          </button>
          {busy && (
            <button
              title="强制停止任务"
              onClick={() => void killRunning()}
              className="flex size-9 shrink-0 items-center justify-center rounded-full border border-destructive/50 text-destructive transition-colors hover:bg-destructive hover:text-destructive-foreground active:scale-95"
            >
              <Square className="size-3.5 fill-current" />
            </button>
          )}
          <button
            title={busy ? "发送(排队执行)" : "发送"}
            className={cn(
              // 圆形发送钮(桌面 36px);进行中仍可发送(排队)
              "flex size-9 shrink-0 items-center justify-center rounded-full transition-colors",
              input.trim()
                ? "bg-primary text-primary-foreground hover:opacity-90"
                : "bg-muted text-muted-foreground"
            )}
            disabled={!input.trim()}
            onClick={() => void send()}
          >
            <ArrowUp className="size-4" strokeWidth={2.25} />
          </button>
        </div>
        </div>
        <p className="mt-1.5 pr-1 text-right text-[10px] text-muted-foreground/60">
          Enter 发送,Shift+Enter 换行;/ 指令,# 技能点名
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
        </>
      )}
    </div>
  )
}
