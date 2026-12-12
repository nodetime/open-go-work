/** 对话页共用子组件(desktop/mobile 双版本同构部分):TurnBubble/
 *  PlanCard/StepsDisclosure 等消息流件 + 输入卡浮层件。结构差异大的
 *  布局(会话树/列表、header、输入卡组装)在各自版本文件里。 */
import { imTaskText, type ImTask } from "@/lib/imTask"
import { memo, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { Check, Copy, Pencil, RotateCcw } from "lucide-react"
import { fmtMB } from "@/hooks/useSessionResources"
import type { SessionResources } from "@/lib/resourcesApi"
import type { PointerEvent as ReactPointerEvent } from "react"
import { Md } from "@/components/Md"
import { getKey, NeedKeyError } from "@/lib/api"
import { GenUICards, genuiFiles } from "@/pages/chat/GenUICard"
import type { CommandItem } from "@/lib/commandsApi"
import type { PlanItem } from "@/lib/plansApi"
import type { UsageContext } from "@/lib/usageApi"
import { fmtTokens } from "@/lib/usageApi"
import { fetchFile } from "@/lib/filesApi"
import type { Turn } from "@/lib/turns"
import {
  persistBaseHeight,
  readRememberedHeight,
  RESIZE_BASE_KEY,
  RESIZE_DRAG_THRESHOLD,
  resizedHeight,
  toggledHeight,
} from "@/lib/inputResize"
import { cn } from "@/lib/utils"
import { extractAttach, stripAttachInjection } from "@/lib/attach"
import { extractQuotes, quoteIcon, quoteLabel, quoteSource, type FileQuote } from "@/lib/quote"
import { DocViewer } from "@/components/DocViewer"
import { CheckCircle2, FileText, Maximize2, XCircle } from "lucide-react"
import { cmdPrefix } from "@/hooks/useChat"
import { TurnChanges } from "@/pages/chat/TurnChanges"
import { TurnProcess, WorkflowSteps } from "@/pages/chat/TurnProcess"
import { assetCacheDeps, getAssetDetail } from "@/lib/assetCache"

/** 项目工作区路径表述(输入条项目区共用):取尾两段(work/p1 形态),无路径空串。 */
export function cwdTail(cwd?: string | null): string {
  if (!cwd) return ""
  const parts = cwd.split("/").filter(Boolean)
  return parts.slice(-2).join("/")
}

/** 消息时间 IM 语感:当天只显 HH:mm,跨天补 M/d;悬停 title 看全量。 */
/** 日期分隔(方案 A,12-05):跨天的轮之间出一条日期线,长会话有骨架
 *  (Codex TUI 同款 daybreak;微信的日期分隔同语感)。 */
export function Daybreak({ date }: { date: string }) {
  return (
    <div className="anim-fade flex items-center gap-3 py-1.5 text-[11px] text-muted-foreground/70">
      <span className="h-px flex-1 bg-border" />
      {date}
      <span className="h-px flex-1 bg-border" />
    </div>
  )
}

/** 轮的本地日期键(与署名时刻同口径):at 缺失/坏值给 null=不出分隔。 */
export function turnDayKey(at?: string): string | null {
  if (!at) return null
  const d = new Date(at)
  if (Number.isNaN(d.getTime())) return null
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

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
  projectId,
  sessionId,
  onPlanAction,
  onRewind,
  onFollowUp,
  onEdit,
  onJumpTurn,
  live,
}: {
  turn: Turn
  projectId?: number
  /** 平台会话 id:回答下方的每轮更改按需拉 diff 用;不传则不画改动块 */
  sessionId?: number
  onPlanAction: (pid: number, action: "approve" | "cancel") => Promise<void>
  onRewind: (turnNo: number, text: string) => Promise<void>
  onFollowUp?: (prompt: string) => void
  /** 修改人类消息:原文回填输入框(Codex 式铅笔,编辑后手动重发) */
  onEdit?: (text: string) => void
  /** P1 已并入标注:点「已并入第 N 轮」跳到目标轮(滚动定位);未传退纯文本 */
  onJumpTurn?: (turnNo: number) => void
  /** 画在未结束轮气泡里的状态行(由 statusSlotFor 给):执行中的轮 = 执行行
   *  (带计时与任务提示);排队中的轮 = 合并的排队提示。执行中的轮不传则退回单纯的
   *  typing 点;排队中的轮不传则整个气泡不画(提问气泡照常,它后面没有可看的东西)。 */
  live?: ReactNode
}) {
  const user = turn.role === "user"
  const at = turn.at ? new Date(turn.at) : null
  const genui = !user && !turn.executing ? genuiFiles(turn.steps) : []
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
    window.setTimeout(() => setMenuOpen(true), 500)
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
    // 两层还原(§4.4 顺序):先剥附件注入段、再反解引用块——正文渲染 clean,
    // 引用 chips 渲染 quotes(点击同回跳)。数据不动,仅渲染层还原。
    const { clean, quotes } = extractQuotes(stripAttachInjection(turn.text))
    return (
      <div className="relative flex flex-col items-end">
        {/* 消息还原保真:引用 chips 与附件条在上(输入卡同款顺序)、
            文字气泡在下(后打字),气泡文本经两层还原——只显示用户当时
            说的话(数据不动,仅渲染层) */}
        {quotes.length > 0 && (
          <div className="mt-1.5 flex animate-pop flex-wrap justify-end gap-1.5">
            {quotes.map((q, i) => (
              <QuoteChip key={`${q.path}#${i}`} q={q} />
            ))}
          </div>
        )}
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
          {clean}
        </p>
        {menuOpen && (
          <div
            ref={menuRef}
            className="anim-fade-up absolute top-full right-0 z-20 mt-1 w-40 rounded-lg border border-border bg-card py-1 shadow-lg"
          >
            {turn.turnNo != null && (
              <button
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-muted active:bg-muted"
                onClick={() => void doRewind()}
              >
                ⟲ 回滚到此刻
              </button>
            )}
            <button
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-muted active:bg-muted"
              onClick={() => {
                setMenuOpen(false)
                void copyText(turn.text, setCopied)
              }}
            >
              {copied ? "已复制" : "复制文本"}
            </button>
            {onEdit && (
              <button
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-muted active:bg-muted"
                onClick={() => {
                  setMenuOpen(false)
                  // 回填两层还原后的净文本(§4.2):引用/附件不进输入框,重发由用户重新圈
                  onEdit(clean)
                }}
              >
                ✏ 修改后重发
              </button>
            )}
          </div>
        )}
        {/* Codex 式消息行脚:时间 + 复制/修改/回滚小图标,气泡下方右对齐常驻;
            浅灰低调,hover/active 加深,触控命中区比视觉大一圈 */}
        <div className="mt-0.5 flex items-center gap-0.5 pr-0.5">
          {at && (
            <span
              className="mr-0.5 text-[10px] tabular-nums text-muted-foreground/60"
              title={at.toLocaleString("zh-CN", { hour12: false })}
            >
              {fmtMsgTime(at)}
            </span>
          )}
          <button
            title="复制文本"
            className="rounded p-1 text-muted-foreground/50 transition-colors hover:bg-muted hover:text-foreground active:bg-muted"
            onClick={() => void copyText(turn.text, setCopied)}
          >
            {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
          </button>
          {onEdit && (
            <button
              title="修改:原文回到输入框,编辑后重发"
              className="rounded p-1 text-muted-foreground/50 transition-colors hover:bg-muted hover:text-foreground active:bg-muted"
              onClick={() => {
                setMenuOpen(false)
                // 与菜单「修改后重发」同源:回填两层还原后的净文本(§4.2)
                onEdit(clean)
              }}
            >
              <Pencil className="size-3.5" />
            </button>
          )}
          {turn.turnNo != null && (
            <button
              title="回滚到此刻"
              className="rounded p-1 text-muted-foreground/50 transition-colors hover:bg-muted hover:text-foreground active:bg-muted"
              onClick={() => void doRewind()}
            >
              <RotateCcw className="size-3.5" />
            </button>
          )}
        </div>
      </div>
    )
  }
  if (turn.queued && !live) return null // 排队中且不是最后一条:状态行合并画在最后一条后面
  // 没传状态行的未结束轮(只读旁观的页面):退回单纯的 typing 点
  const dots = (
    <div className="flex items-center gap-1 py-1" aria-label="执行中">
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70" />
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:150ms]" />
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:300ms]" />
    </div>
  )
  /* AI 回答不套卡片(参照 Qoder / WorkBuddy / Orca,靠留白分隔,视觉更松):一行轻量轮头
   * (轮号/时刻/送达/复制),其下先过程后回答——过程按时间顺序在上(执行中实时铺开,结束收成
   * 「已完成 · 汇总」一行),回答是交付物在下。排队中与已并入的轮没有自己的过程。 */
  const isWorkflow = turn.steps?.some((s) => s.tool === "agent")
  const process = isWorkflow ? (
    <WorkflowSteps steps={turn.steps!} live={turn.executing} />
  ) : turn.queued || turn.mergedInto != null ? null : (
    <TurnProcess
      steps={turn.steps ?? []}
      startAt={turn.at}
      answer={turn.text}
      executing={!!turn.executing}
      failed={turn.failed}
      duration={turn.duration}
      changedFiles={turn.changedFiles}
      live={live}
      className={turn.executing ? undefined : "mb-3"}
    />
  )
  return (
    <div className="group/msg min-w-0">
      {/* 轮头:轮号锚 + 时刻 + 送达;右侧复制交付物。无底色无边线,只是一行灰色小字 */}
      <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 pb-1.5 text-[11px] tabular-nums text-muted-foreground">
        <span className="font-bold text-grow-ink">
          {turn.turnNo != null ? `#${turn.turnNo}` : "云端智能体"}
        </span>
        {at && (
          <span title={at.toLocaleString("zh-CN", { hour12: false })}>{fmtMsgTime(at)}</span>
        )}
        {turn.executing && <span className="font-medium text-grow-ink">运行中</span>}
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
                ? "bg-grow/20 text-grow-ink"
                : "bg-destructive/10 text-destructive",
            )}
          >
            {turn.deliveries.every((d) => d.status === "sent") ? "💬已送达" : "💬投递失败"}
          </span>
        )}
        {/* 工具数、文件改动、耗时已移进卡体顶部的过程折叠行(「已完成 8m56s · 汇总」) */}
        {!turn.plan && !turn.executing && !turn.queued && (
          <button
            title="复制全文"
            onClick={() => void copyText(turn.text, setCopied)}
            className={cn(
              "ml-auto rounded px-2 py-1.5 text-[11px] transition-opacity",
              copied
                ? "text-grow-ink opacity-100"
                : "opacity-50 hover:text-primary md:opacity-0 md:group-hover/msg:opacity-100"
            )}
          >
            {copied ? "已复制" : "复制"}
          </button>
        )}
      </p>
      {/* 过程在上,交付正文在下(文档级排版);不再有卡片内边距,与页面列左对齐 */}
      <div className="min-w-0">
        {process}
        {turn.plan ? (
          <PlanCard
            plan={turn.plan}
            projectId={projectId}
            onApprove={() => void onPlanAction(turn.plan!.id, "approve")}
            onCancel={() => void onPlanAction(turn.plan!.id, "cancel")}
          />
        ) : turn.mergedInto != null ? (
          /* P1 已并入:忙时插队的消息被 CC 并进在跑的轮一起回答——回复不复制
             (挂在吸收轮,复制会双份),只指路;点按跳到目标轮看全文 */
          <p className="text-xs text-muted-foreground">
            {onJumpTurn ? (
              <button
                className="rounded px-0.5 py-0.5 underline decoration-dotted underline-offset-4 transition-colors hover:text-foreground active:text-foreground"
                onClick={() => onJumpTurn(turn.mergedInto!)}
              >
                ↩ 已并入第 {turn.mergedInto} 轮一起回答
              </button>
            ) : (
              <span>↩ 已并入第 {turn.mergedInto} 轮一起回答</span>
            )}
          </p>
        ) : turn.queued ? (
          /* 排队中:还没开始,不计时、不转圈(状态行由调用方传,只挂在最后一条排队轮上) */
          live
        ) : turn.executing ? (
          /* 执行中:普通轮的阶段性的话与活性行都在上方过程里(活性行在过程顶部);
             workflow 编排卡不讲话,阶段性正文与活性行照旧画在这里 */
          isWorkflow ? (
            <>
              {turn.text && <Md text={turn.text} className="text-[15px] leading-relaxed" />}
              {live ?? dots}
            </>
          ) : null
        ) : (
          <Md text={turn.text} className="text-[15px] leading-relaxed" />
        )}
        {genui.length > 0 && projectId != null && onFollowUp && (
          <GenUICards projectId={projectId} files={genui} onFollowUp={onFollowUp} />
        )}
        {/* 每轮更改(参照 Orca):轮结束后在回答下方列改动文件与增删行数 */}
        {!turn.executing && !turn.queued && turn.turnNo != null && sessionId != null &&
          turn.changedFiles && turn.changedFiles.length > 0 && (
          <TurnChanges sessionId={sessionId} turnNo={turn.turnNo} files={turn.changedFiles} />
        )}
      </div>
    </div>
  )
}

export const MTurnBubble = memo(TurnBubble)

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
      const r = await fetch(`/api/projects/${projectId}/latest-plan`, {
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
      setFileMsg(e instanceof Error && e.message ? e.message : "打开失败")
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
    <div className="w-full rounded-lg border border-t-2 border-border border-t-primary/70 bg-card p-3.5">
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
            className="rounded p-1 text-muted-foreground/60 transition-colors hover:text-primary"
            title="打开项目里的计划文件(md)"
            onClick={() => void openPlanFile()}
          >
            <FileText className="size-3.5" strokeWidth={1.75} />
          </button>
        )}
        {fileMsg && <span className="text-[10px] text-muted-foreground/70">{fileMsg}</span>}
      </div>
      <Md text={plan.plan_text} />
      {plan.status === "running" && (
        <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
          CC 正在后台调研与执行,过程步骤随事件流上屏;需要你决策时下方会出现
          <span className="mx-0.5 text-accent-foreground">审批卡</span>
          ——110 秒无人应答会自动拒绝,记得盯一下。
        </p>
      )}
      {viewer && (
        <DocViewer
          title={`方案 · ${m.text.replace(/^[^\w一-鿿]+/, "")}`}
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
            className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-xs text-primary-foreground transition-opacity hover:opacity-90 active:opacity-90"
            onClick={onApprove}
          >
            <CheckCircle2 className="size-3.5" /> 批准执行
          </button>
          <button
            className="inline-flex items-center gap-1 rounded-md border border-border px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
            onClick={onCancel}
          >
            <XCircle className="size-3.5" /> 取消
          </button>
        </div>
      )}
      {(plan.status === "done" || plan.status === "failed") && plan.result && (
        <div className="mt-3 border-t border-dashed border-border pt-2.5">
          <div className="mb-1 text-[11px] text-muted-foreground">执行结果</div>
          <Md text={plan.result} />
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
    // 鉴权注入:assetCache 为零 alias 依赖(node --test 直跑),key 由本接入点提供,
    // 请求写法(X-Admin-Key 头 + path 参数)与原先完全一致
    assetCacheDeps.getAdminKey = getKey
    getAssetDetail(path)
      .then(({ url: u, source: s }) => {
        if (!alive) return
        setUrl(u)
        setSource(s)
      })
      .catch(() => alive && setMiss(true))
    return () => {
      alive = false
      // 12-11 缓存改造:blob URL 生命周期由模块级 LRU 接管(assetCache.ts),
      // 卸载不再 revoke——虚拟化滚动回来直接命中,50MB 上限统一淘汰释放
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
      className="anim-fade fixed inset-0 z-50 flex flex-col items-center justify-center bg-black/85 p-6"
      onClick={onClose}
    >
      <img src={url} alt="" className="max-h-[76vh] max-w-[88vw] rounded-xl shadow-2xl" />
      <p className="mt-4 text-xs text-muted-foreground">
        来源:
        {source === "oss" ? (
          <span className="ml-1 text-amber-500">☁ OSS 回源(30 天内可看)</span>
        ) : (
          <span className="ml-1 text-grow-ink">本地文件 · 零 OSS 流量</span>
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
            (source === "oss" ? "bg-accent/90" : "bg-black/60")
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
export function DispatchCopy() {
  const [msg, setMsg] = useState("")
  const copy = async () => {
    try {
      const res = await fetch("/api/cc-dispatch", {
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
      <button className="transition-colors hover:text-foreground active:text-foreground" onClick={() => void copy()}>
        ⧉ 复制最近 CC 调度全貌
      </button>
      {msg && <span>{msg}</span>}
    </div>
  )
}

/** P1 失败闸门黄条:上一轮失败,排队消息已暂停自动喂入(Orca 式闸门——
 *  失败后不再自动重试喂消息,人工确认才继续);「恢复」清闸门并按序补喂。 */
export function QueuePausedBar({
  onResume,
  busyResume,
}: {
  onResume: () => void
  busyResume?: boolean
}) {
  return (
    <div
      role="status"
      className="flex items-center gap-2 rounded-lg border border-amber-500/50 bg-accent/10 px-3 py-1.5 text-xs text-amber-700 dark:text-amber-400"
    >
      <span className="shrink-0">⚠ 上一轮失败,排队消息已暂停</span>
      <button
        disabled={busyResume}
        onClick={onResume}
        className="ml-auto shrink-0 rounded-md border border-amber-500/60 px-2 py-0.5 font-medium transition-colors hover:bg-accent/20 active:bg-accent/20 disabled:opacity-50"
      >
        {busyResume ? "恢复中…" : "恢复"}
      </button>
    </div>
  )
}

/** 排队中提示行:同一会话一次只跑一轮,后到的消息要等。不计时——它还没开始,
 *  挂个「执行中 Ns」只会让人以为卡住了(2026-11-30 用户实报)。 */
export function QueuedIndicator({ count }: { count: number }) {  return (
    <div className="flex items-center gap-2 py-1 text-xs text-muted-foreground" aria-label="排队中">
      <span className="inline-flex shrink-0 gap-1" aria-hidden>
        <span className="size-1.5 rounded-full bg-muted-foreground/45" />
        <span className="size-1.5 rounded-full bg-muted-foreground/45" />
        <span className="size-1.5 rounded-full bg-muted-foreground/45" />
      </span>
      <span className="shrink-0">排队中</span>
      <span className="min-w-0 truncate text-muted-foreground/60">
        {count > 1 ? `${count} 条消息` : "这条消息"}等前面的任务跑完再依次执行
      </span>
    </div>
  )
}

/** 未结束轮的状态行挂在哪一轮上(两版共用):
 *  - 执行中的轮 → 执行行(计时 + 任务提示);
 *  - 排队中的轮 → 只在最后一条上画一条合并的排队提示。此刻在跑的那轮不在列表里时
 *    (被事件窗口裁掉了),执行行画在排队提示上面——顺序才是「先执行、后排队」。
 *  调用方保证 live 在不忙时为空。 */
export function statusSlotFor(
  t: Turn,
  i: number,
  ctx: { live?: ReactNode; queuedIdx: number[]; executing: boolean },
): ReactNode {
  if (t.executing) return ctx.live
  if (!t.queued || i !== ctx.queuedIdx[ctx.queuedIdx.length - 1]) return undefined
  return (
    <>
      {!ctx.executing && ctx.live}
      <QueuedIndicator count={ctx.queuedIdx.length} />
    </>
  )
}

/** 执行指示行:计时自持(2026-12-11 性能)——此前 busySec 挂在 useChat,
 *  每秒 setState 打穿 ProjectsPage 整树;现在只有这一小块自己重渲。 */
export function ExecIndicator({ busy, imTask }: { busy: boolean; imTask: ImTask | null }) {
  const [busySec, setBusySec] = useState(0)
  useEffect(() => {
    if (!busy) return
    setBusySec(0)
    const t = setInterval(() => setBusySec((x) => x + 1), 1000)
    return () => clearInterval(t)
  }, [busy])
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      <span className="inline-flex shrink-0 gap-1">
        <Dot delay="0ms" />
        <Dot delay="160ms" />
        <Dot delay="320ms" />
      </span>
      <span className="shrink-0">执行中</span>
      <span className="shrink-0 tabular-nums">{busySec}s</span>
      {imTask ? (
        <span className="min-w-0 truncate text-muted-foreground/60">({imTaskText(imTask)})</span>
      ) : (
        <span className="min-w-0 truncate text-muted-foreground/60">(长任务可能需要几分钟)</span>
      )}
    </div>
  )
}

/** 空状态工牌:云端智能体的在场证明;示例指令即邀请行动。 */
export function EmptyHero({ projectName, onSample }: {
  projectName?: string; onSample: (s: string) => void
}) {
  return (
    <div className="py-16 text-center">
      <div className="mx-auto flex size-12 items-center justify-center rounded-xl bg-primary text-lg font-bold text-primary-foreground">
        微
      </div>
      <h2 className="mt-3 text-base font-semibold">云端智能体 · {projectName}</h2>
      <p className="mx-auto mt-1.5 max-w-sm text-[13px] leading-relaxed text-muted-foreground">
        它能读写项目工作区、跑命令、改代码——你在微信、飞书、钉钉或这里说的话,背后是同一个它。
      </p>
      <div className="mt-4 flex flex-wrap justify-center gap-2">
        {["/plan 重构登录页", "#copywriting 写个标题"].map((s) => (
          <button
            key={s}
            onClick={() => onSample(s)}
            className="rounded-full border border-border bg-card px-3 py-1.5 font-mono text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary active:border-primary/40 active:text-primary"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  )
}

/** 「有新对话」浮钮:读历史时新消息到了,点按跳底。 */
export function NewMsgsPill({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="anim-fade-up sticky bottom-2 mx-auto mt-2 flex items-center gap-1 rounded-full bg-primary px-3.5 py-1.5 text-xs font-medium text-primary-foreground shadow-lg active:scale-95"
    >
      ↓ 有新对话
    </button>
  )
}

/** 待发送附件 chips(输入卡上方,两版共用):随消息一起发出。 */
export function PendingChips({ files, onRemove }: {
  files: File[]; onRemove: (f: File) => void
}) {
  if (files.length === 0) return null
  return (
    <div className="mb-1.5 flex animate-pop items-center gap-1.5 overflow-x-auto">
      {files.map((f) => (
        <span key={`${f.name}:${f.size}`} className="flex shrink-0 items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
          {/\.png|\.jpe?g|\.gif|\.webp|\.bmp$/i.test(f.name) ? "🖼" : f.name.endsWith(".txt") ? "📄" : "📎"} {f.name}
          <button className="px-0.5 opacity-60 hover:opacity-100 active:opacity-100" onClick={() => onRemove(f)}>×</button>
        </span>
      ))}
    </div>
  )
}

/** 引用 chip 回跳(原则五:定位是一等公民):广播 ogw:open-file,负载
 *  {path, line: from};监听接线在 B5(桌面/移动输入卡),本批只保证事件
 *  负载正确。预览态引用 from=0:落地端找不到该行即不高亮,自然降级为
 *  只打开文件。 */
function openQuote(q: FileQuote) {
  window.dispatchEvent(
    new CustomEvent("ogw:open-file", { detail: { path: q.path, line: q.from } }),
  )
}

/** 单个引用 chip(输入卡 QuoteChips 与 user 气泡回显共用):短显 quoteLabel
 *  (文件名优先,原则五),title 放全路径+来源说明(小白体验整改:两个卡片
 *  长得一样分不清来源,12-05 实弹走查);点击回跳打开文件定位。
 *  onRemove 只在输入卡草稿传(× 移除,评审 must-fix:反悔要有手段),
 *  气泡回显是已发送历史,不可移除不传。 */
function QuoteChip({ q, onRemove }: { q: FileQuote; onRemove?: (q: FileQuote) => void }) {
  return (
    <span
      title={`${q.path}(${quoteSource(q)}),点击打开定位`}
      className="flex shrink-0 items-center gap-1 rounded-full bg-muted py-0.5 pl-2 text-[11px] text-muted-foreground transition-colors hover:bg-border hover:text-foreground"
    >
      <button type="button" onClick={() => openQuote(q)} className="pr-0.5">
        {quoteIcon(q)} {quoteLabel(q)}
      </button>
      {onRemove != null && (
        <button
          type="button"
          title="移除这条引用"
          onClick={() => onRemove(q)}
          className="pr-1.5 opacity-60 hover:opacity-100 active:opacity-100"
        >
          ×
        </button>
      )}
    </span>
  )
}

/** 待发送引用 chips(输入卡上方,两版共用,PendingChips 同族):选中引用
 *  攒批暂存、随下一条消息一起发出(原则四);无引用零渲染(与
 *  PendingChips 空手返回同款);onRemove 由输入卡传入(setQuotes 过滤,
 *  引用对象是同一引用,按引用相等剔除)。 */
export function QuoteChips({
  quotes,
  onRemove,
}: {
  quotes: FileQuote[]
  onRemove?: (q: FileQuote) => void
}) {
  if (quotes.length === 0) return null
  return (
    <div className="mb-1.5 flex animate-pop items-center gap-1.5 overflow-x-auto">
      {quotes.map((q, i) => (
        <QuoteChip key={`${q.path}#${i}`} q={q} onRemove={onRemove} />
      ))}
    </div>
  )
}

/** 指令面板浮层内容(两版共用):指令/技能分组清单,容器定位在各自输入卡。 */
export function CmdPanel({ matches, idx, onPick }: {
  matches: CommandItem[]
  idx: number
  onPick: (c: CommandItem) => void
}) {
  return (
    <div className="anim-fade-up absolute bottom-full left-0 right-0 z-10 mb-2 max-h-64 overflow-y-auto rounded-md border border-border bg-card text-xs shadow-lg">
      <p className="border-b border-border px-3 py-1.5 text-[10px] text-muted-foreground">
        / 指令  # 技能  ↑↓ 选择  Enter/Tab 补全  Esc 关闭
      </p>
      {(["native", "command", "skill"] as const).map((kind) => {
        const group = matches.filter((c) => (c.kind ?? "command") === kind)
        if (!group.length) return null
        return (
          <div key={kind}>
            <p className="bg-muted/40 px-3 py-1 text-[10px] font-medium text-muted-foreground">
              {kind === "native"
                ? "原生命令 CLI(透传即执行·不烧模型)"
                : kind === "command"
                  ? "指令 command"
                  : "技能 skill(# 点名)"}
            </p>
            {group.map((c) => {
              const i = matches.indexOf(c)
              return (
                <button
                  key={`${kind}:${c.pack}:${c.name}`}
                  className={cn(
                    "flex w-full items-baseline gap-2 px-3 py-2 text-left",
                    i === Math.min(idx, matches.length - 1)
                      ? "bg-muted"
                      : "hover:bg-muted/50 active:bg-muted/50"
                  )}
                  onClick={() => onPick(c)}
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
  )
}

/** 模型菜单内容(两版共用):默认档 + enabled 别名清单。 */
export function ModelMenuList({ aliases, defaultHint, current, onPick }: {
  aliases: readonly string[]
  defaultHint: string
  current?: string | null
  onPick: (alias: string) => void
}) {
  return (
    <div className="anim-fade-up absolute bottom-full left-0 z-10 mb-2 w-48 rounded-lg border border-border bg-card py-1 shadow-lg">
      <button
        className={cn(
          "flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted active:bg-muted",
          !current && "font-medium text-primary"
        )}
        onClick={() => onPick("")}
      >
        <span className="flex-1">默认模型</span>
        <span className="text-[10px] text-muted-foreground">{defaultHint}</span>
        {!current && <CheckCircle2 className="size-3.5" />}
      </button>
      {aliases.map((alias) => (
        <button
          key={alias}
          className={cn(
            "flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-muted active:bg-muted",
            current === alias && "font-medium text-primary"
          )}
          onClick={() => onPick(alias)}
        >
          <span className="flex-1">{alias}</span>
          {current === alias && <CheckCircle2 className="size-3.5" />}
        </button>
      ))}
    </div>
  )
}

/** 上下文水位环(12-05 实报"图标一成不变"):迷你环形随真实占用填充,
 *  pct = context_tokens / context_limit(后端按模型窗口映射)。
 *  分档变色:<70% 橄榄绿 / ≥70% 琥珀 / ≥90% 红——数字与环同 tone,
 *  悬停 title 报水位百分比与分母。14px 原位替换静态 Gauge。 */
function ctxTone(pct: number) {
  return pct >= 90 ? "text-red-500" : pct >= 70 ? "text-amber-500" : "text-grow-ink"
}
function ctxPct(usage: UsageContext) {
  const limit = usage.context_limit || 200_000
  return Math.min(100, Math.round((usage.context_tokens / limit) * 100))
}
/** 数字位(与环同 tone):60.2k 随水位变色。 */
export function CtxNum({ usage }: { usage: UsageContext }) {
  return <span className={ctxTone(ctxPct(usage))}>{fmtTokens(usage.context_tokens)}</span>
}
export function CtxGauge({ usage }: { usage: UsageContext }) {
  const pct = ctxPct(usage)
  const tone = ctxTone(pct)
  const C = 2 * Math.PI * 6 // r=6 周长≈37.7
  return (
    <span
      className={cn("inline-flex size-3.5 shrink-0", tone)}
      title={`上下文水位 ${pct}% · ${fmtTokens(usage.context_tokens)} / ${fmtTokens(usage.context_limit || 200_000)}`}
    >
      <svg viewBox="0 0 16 16" className="size-3.5 -rotate-90" aria-hidden>
        <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2.5" className="opacity-15" />
        <circle
          cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2.5"
          strokeLinecap="round" strokeDasharray={C} strokeDashoffset={C * (1 - pct / 100)}
        />
      </svg>
    </span>
  )
}

/** 上下文弹卡内容(两版共用):占用总量 + 构成(估算)+ 最大的轮次。
 *  align:锚定按钮左缘/右缘展开(Mobile 项目区右端用 right 防溢出屏缘)。 */
export function CtxPopup({ usage, align = "left" }: { usage: UsageContext; align?: "left" | "right" }) {
  const cachePct = Math.round(
    (usage.cache_read /
      Math.max(
        usage.input_tokens + usage.output_tokens + usage.cache_read,
        1
      )) * 100
  )
  // 构成(估算口径):历史消息 / 系统与工具(含技能包、MCP)
  const hist = usage.history_tokens ?? 0
  const fixed = usage.fixed_tokens ?? 0
  const histPct = Math.round((hist / Math.max(hist + fixed, 1)) * 100)
  return (
    <div className={
      "anim-fade-up absolute bottom-full z-10 mb-2 w-64 rounded-lg border border-border bg-card py-2 shadow-lg " +
      (align === "right" ? "right-0" : "left-0")
    }>
      <div className="px-3">
        <span className="block text-base font-semibold tabular-nums text-foreground">
          {usage.context_tokens.toLocaleString()}
          <span className="ml-1 text-[11px] font-normal text-muted-foreground">
            tokens 上下文
          </span>
        </span>
        <span className={cn("mt-0.5 block font-mono text-[10px]", ctxTone(ctxPct(usage)))}>
          {usage.model || "—"} · 水位 {ctxPct(usage)}%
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
      {usage.breakdown && usage.breakdown.length > 0 && (
        <div className="mt-1.5 border-t border-border px-3 pt-1.5">
          <p className="mb-1 text-[10px] font-medium text-muted-foreground">
            最大的轮次
          </p>
          {usage.breakdown.map((b, i) => (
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
          <span className="tabular-nums">{usage.requests} 次</span>
        </span>
        <span className="flex justify-between text-[11px]">
          <span className="text-muted-foreground">输入 / 输出</span>
          <span className="tabular-nums">
            {fmtTokens(usage.input_tokens)} / {fmtTokens(usage.output_tokens)}
          </span>
        </span>
        <span className="mt-1 flex justify-between text-[10px] text-muted-foreground">
          <span>缓存命中</span>
          <span className="tabular-nums">{cachePct}%</span>
        </span>
      </div>
    </div>
  )
}

/** 资源弹卡内容(两版共用,D1 口径=该会话 CC 进程树):
 *  CPU/内存条 + 进程树表(降序)+ 空闲态「池已回收,最近值」。 */
export function ResPanel({ data }: { data: SessionResources }) {
  const cur = data.active ? data : data.last ?? null
  if (!cur) {
    return (
      <div className="w-64 rounded-lg border border-border bg-card px-3 py-3 text-center text-xs text-muted-foreground">
        尚无采样
      </div>
    )
  }
  const cpu = Math.min(100, cur.cpu_pct ?? 0)
  const memPct = Math.min(100, ((cur.rss_mb ?? 0) / 4096) * 100)
  return (
    <div className="anim-fade-up w-64 rounded-lg border border-border bg-card py-2 shadow-lg">
      <div className="flex items-baseline justify-between px-3">
        <span className="text-xs font-semibold text-foreground">会话资源</span>
        {!data.active && (
          <span className="text-[10px] text-muted-foreground">池已回收,最近值</span>
        )}
      </div>
      <div className="mt-1.5 space-y-2 px-3">
        <div>
          <div className="flex justify-between text-[10px] text-muted-foreground">
            <span>CPU</span>
            <span className="tabular-nums text-foreground">{(cur.cpu_pct ?? 0).toFixed(1)}%</span>
          </div>
          <div className="mt-0.5 h-1.5 overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full transition-all"
              style={{
                width: `${Math.max(2, cpu)}%`,
                background: cpu > 60 ? "var(--destructive)" : "var(--primary)",
              }}
            />
          </div>
        </div>
        <div>
          <div className="flex justify-between text-[10px] text-muted-foreground">
            <span>内存(进程树)</span>
            <span className="tabular-nums text-foreground">{fmtMB(cur.rss_mb ?? 0)}</span>
          </div>
          <div className="mt-0.5 h-1.5 overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-primary/70 transition-all"
              style={{ width: `${Math.max(2, memPct)}%` }}
            />
          </div>
        </div>
      </div>
      <span className="my-1.5 block border-t border-border" />
      <div className="px-3">
        <p className="mb-1 text-[10px] font-medium text-muted-foreground">进程树</p>
        {(cur.procs ?? []).map((p) => (
          <div
            key={p.pid}
            className="flex items-baseline justify-between py-0.5 font-mono text-[10px] text-muted-foreground"
          >
            <span className="max-w-28 truncate text-foreground">{p.cmd}</span>
            <span className="tabular-nums">
              {p.cpu.toFixed(1)}%  {fmtMB(p.mem_mb)}
            </span>
          </div>
        ))}
        <p className="mt-1 text-[10px] text-muted-foreground/60">
          每 2s 刷新(打开时)
        </p>
      </div>
    </div>
  )
}

/** 输入卡上缘拖高手柄(两版共用):上拖变高、下拖收矮,拖到底(回到内容自然高)恢复
 *  自动;双击复位。基准高走 useChat.inputBaseH(localStorage 记忆),内容多时照旧自动长高。
 *
 *  触摸与滚动的分工(2026-12-12):通栏薄条横在拇指上滑的起步区——整条吃触摸,上滑手势会被
 *  整个劫持(2026-12-11 实报:输入框被拖到 500px、消息区被挤没、触顶加载永不触发);整条不
 *  吃触摸,手机上又拖不了输入框(2026-12-12 实报)。所以触屏上只有中间那颗药丸吃触摸
 *  (index.css 按 pointer 分流),两侧让给手势;药丸上拖动=调高(位移过阈值才算拖),
 *  轻点=展开/收起。鼠标照旧:整条可拖、双击复位。算术见 lib/inputResize.ts。 */
export function InputResizeBar({
  textareaRef,
  baseH,
  onBase,
}: {
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
  baseH: number | null
  onBase: (h: number | null) => void
}) {
  const start = useRef<{ y: number; h: number; min: number; id: number; moved: boolean } | null>(null)
  const naturalH = () =>
    Number(textareaRef.current?.dataset.naturalH ?? 0) || textareaRef.current?.offsetHeight || 96

  const begin = (e: React.PointerEvent<HTMLElement>) => {
    const current = baseH ?? textareaRef.current?.offsetHeight ?? 96
    start.current = { y: e.clientY, h: current, min: Math.min(naturalH(), current), id: e.pointerId, moved: false }
  }
  const move = (e: React.PointerEvent<HTMLElement>) => {
    const s = start.current
    if (!s || s.id !== e.pointerId) return
    const dy = s.y - e.clientY
    if (!s.moved) {
      if (Math.abs(dy) < RESIZE_DRAG_THRESHOLD) return
      s.moved = true
      try {
        e.currentTarget.setPointerCapture(e.pointerId)
      } catch {
        /* 指针已抬起 */
      }
    }
    onBase(resizedHeight(s, Math.round(dy), window.innerHeight))
  }
  const end = (e: React.PointerEvent<HTMLElement>) => {
    const s = start.current
    start.current = null
    if (!s || s.id !== e.pointerId || s.moved) return
    // 没拖动过 = 轻点。手机上没有可靠的「双击复位」,拖也不总是好使:轻点就是展开/收起
    if (e.pointerType === "mouse") return
    const remembered = readRememberedHeight(localStorage.getItem(RESIZE_BASE_KEY))
    onBase(toggledHeight(baseH, naturalH(), window.innerHeight, remembered))
  }
  const cancel = () => {
    start.current = null
  }
  const reset = () => {
    persistBaseHeight(null)
    onBase(null)
  }

  return (
    <div
      role="separator"
      aria-orientation="horizontal"
      aria-label="输入框高度"
      title="拖动调输入框高度(双击复位;手机上轻点药丸展开/收起)"
      className="input-resize-strip absolute -top-1.5 left-0 right-0 z-10 h-3 cursor-row-resize"
      onPointerDown={(e) => {
        if (e.pointerType === "mouse") {
          e.currentTarget.setPointerCapture(e.pointerId)
          begin(e)
        }
      }}
      onPointerMove={move}
      onPointerUp={end}
      onPointerCancel={cancel}
      onDoubleClick={reset}
    >
      {/* 药丸:触屏上唯一吃触摸的部分,命中区 48×24(视觉上只是一道细线) */}
      <div
        className="input-resize-pill touch-none mx-auto -mt-2 flex h-6 w-12 cursor-row-resize items-center justify-center"
        onPointerDown={(e) => {
          // 鼠标交给外层整条处理;触摸/触笔从这里起拖
          if (e.pointerType !== "mouse") begin(e)
        }}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={cancel}
      >
        <span className="h-1 w-10 rounded-full bg-border" />
      </div>
    </div>
  )
}
