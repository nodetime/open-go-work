/** 轮次过程展示:回答上方的折叠行 + 过程叙事(中途的话 / 思考 / 工具组 / 错误)。
 *
 *  组装规则在 lib/story(纯函数,有单测),这里只管呈现与展开:执行中整段展开、只展开最后
 *  一组;结束后整段收成一行。用户点过就以用户为准(useDisclosure)。workflow 轮的编排卡
 *  (WorkflowSteps)也是过程展示,一并放在这里。 */
import { useMemo, useState, type ComponentType, type ReactNode } from "react"
import { Brain, CheckCircle2, ChevronRight, Cog, FilePen, FileText, Gauge, Terminal, Wrench, XCircle } from "lucide-react"
import { Md } from "@/components/Md"
import type { ChangedFile, TurnStep } from "@/lib/sessionsApi"
import {
  buildStory,
  callInput,
  fmtDur,
  storyCounts,
  summaryText,
  type GroupRow,
  type StoryCall,
  type StoryItem,
} from "@/lib/story"
import { cn } from "@/lib/utils"

type ToolsItem = Extract<StoryItem, { type: "tools" }>

const ROW_BUTTON =
  "flex w-full min-w-0 items-center gap-1.5 rounded px-1 py-0.5 text-left transition-colors hover:bg-muted/50 active:bg-muted"

/** 战役卡片(ADR-003 一期):workflow 轮的编排可视化。
 *
 * 数据源是 watcher 落的 turn_event steps:tool_use(tool=agent,payload 带
 * {phase,label})= 代理启动;tool_result(text 以 "label:" 开头)= 该代理
 * 完成。payload 是我们自己写的结构化 JSON(非 CC 格式,防腐层产物)。
 */
export function WorkflowSteps({ steps, live }: { steps: TurnStep[]; live?: boolean }) {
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
        <Gauge className="size-3.5 shrink-0 text-grow-ink/70" />
        <span className="truncate">Workflow · {agents.length} 个代理</span>
        <span className="tabular-nums">
          {doneCount}/{agents.length}
        </span>
        {running && <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" />}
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
                      <AgentStatusMark done={done} running={running} />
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

/** 子代理状态标:子代理行与 WorkflowSteps 共用同一套。 */
function AgentStatusMark({ done, running }: { done: boolean; running: boolean }) {
  if (done) return <CheckCircle2 className="size-3.5 shrink-0 text-grow-ink" />
  if (running) return <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" />
  return <span className="size-1.5 shrink-0 rounded-full bg-muted-foreground/40" title="未见完成事件" />
}

/** 展开状态:用户点过以用户为准;没点过跟默认值走(默认值随执行状态变,于是能自动展开/收起)。 */
function useDisclosure(byDefault: boolean): [boolean, () => void] {
  const [manual, setManual] = useState<boolean | null>(null)
  const open = manual ?? byDefault
  return [open, () => setManual(!open)]
}

function inputStr(inp: Record<string, unknown> | null, key: string): string | null {
  const v = inp?.[key]
  return typeof v === "string" && v ? v : null
}

/** 详情块(入参 / 输出 / 思考正文共用):限高滚动,等宽排版。 */
function DetailBlock({ label, text }: { label?: string; text: string }) {
  if (!text) return null
  return (
    <div className="mt-0.5 mb-1">
      {label && <div className="mb-0.5 text-[10px] font-medium text-muted-foreground/70">{label}</div>}
      <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/50 p-2 font-mono text-[10.5px] leading-relaxed text-foreground/80">
        {text}
      </pre>
    </div>
  )
}

/** 调用的展开体:入参 + 它自己的输出(输出优先取正文,原始块 JSON 只做兜底)。 */
function CallDetail({ call }: { call: StoryCall }) {
  const output = call.result ? call.result.text || call.result.payload : ""
  return (
    <>
      <DetailBlock label="入参" text={call.use.payload || call.use.text} />
      <DetailBlock label="输出" text={output} />
    </>
  )
}

/** 行尾:耗时 + 状态(失败标红 / 进行中脉冲 / 未见结果灰点)+ 展开提示。 */
function RowTail({ call, executing, open }: { call: StoryCall; executing: boolean; open: boolean }) {
  return (
    <span className="ml-auto flex shrink-0 items-center gap-1.5 text-[11px]">
      {call.durSec != null && <span className="tabular-nums text-muted-foreground/70">{fmtDur(call.durSec)}</span>}
      {call.failed ? (
        <XCircle className="size-3 text-destructive" aria-label="失败" />
      ) : !call.result ? (
        <span
          className={cn("size-1.5 rounded-full", executing ? "animate-pulse bg-primary" : "bg-muted-foreground/40")}
          title={executing ? "进行中" : "未见完成事件"}
        />
      ) : null}
      <span className="text-muted-foreground/60">{open ? "收起" : "详情"}</span>
    </span>
  )
}

interface CallRowProps {
  call: StoryCall
  executing: boolean
}

/** 调用行骨架:头部可点开,展开体是入参与输出。各类行只负责头部的图标与主体文字。 */
function CallRow({ call, executing, title, children }: CallRowProps & { title?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <li className="min-w-0">
      <button onClick={() => setOpen((v) => !v)} title={title} className={ROW_BUTTON}>
        {children}
        <RowTail call={call} executing={executing} open={open} />
      </button>
      {open && <CallDetail call={call} />}
    </li>
  )
}

function CommandRow({ call, executing }: CallRowProps) {
  const cmd = inputStr(callInput(call.use), "command") ?? call.use.text
  return (
    <CallRow call={call} executing={executing} title={cmd}>
      <Terminal className="size-3 shrink-0 text-grow-ink/70" strokeWidth={1.75} />
      <code className="min-w-0 flex-1 truncate font-mono text-[11px] text-foreground/85">{cmd}</code>
    </CallRow>
  )
}

const OP_BADGES: Record<string, string> = {
  edit: "编辑",
  write: "新建",
  multiedit: "多改",
  notebookedit: "笔记",
}

function FileRow({ call, executing }: CallRowProps) {
  const inp = callInput(call.use)
  const path = inputStr(inp, "file_path") ?? inputStr(inp, "notebook_path") ?? call.use.text
  return (
    <CallRow call={call} executing={executing} title={path}>
      <FilePen className="size-3 shrink-0 text-muted-foreground" strokeWidth={1.75} />
      <span className="shrink-0 rounded-full bg-muted px-1.5 py-px text-[10px] font-medium text-muted-foreground">
        {OP_BADGES[call.use.tool.toLowerCase()] ?? call.use.tool}
      </span>
      {/* dir=rtl 让超长路径从左侧截断(文件名是辨识段);前置 LRM 钉住方向,
          纯中性字符开头的前导 / 会被 bidi 重排甩到行尾 */}
      <code dir="rtl" className="min-w-0 flex-1 truncate font-mono text-[11px] text-foreground/85">
        {"‎" + path}
      </code>
    </CallRow>
  )
}

function AgentRow({ call, executing }: CallRowProps) {
  const inp = callInput(call.use)
  const name = inputStr(inp, "subagent_type") ?? inputStr(inp, "agent_type") ?? call.use.tool
  return (
    <CallRow call={call} executing={executing}>
      <AgentStatusMark done={!!call.result} running={executing && !call.result} />
      <span className="shrink-0 text-[11px] font-medium text-foreground/90">{name}</span>
      {call.use.text && (
        <span className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground" title={call.use.text}>
          {call.use.text}
        </span>
      )}
    </CallRow>
  )
}

function ApprovalRow({ call, executing }: CallRowProps) {
  const done = !!call.result
  return (
    <CallRow call={call} executing={executing}>
      {done ? (
        <CheckCircle2 className="size-3 shrink-0 text-grow-ink" />
      ) : (
        <span className="size-1.5 shrink-0 rounded-full bg-amber-500" />
      )}
      <span className="min-w-0 flex-1 truncate text-[11px] text-foreground/85">{call.use.text || "需要你确认"}</span>
      <span
        className={cn(
          "shrink-0 rounded-full px-1.5 py-px text-[10px] font-medium",
          done ? "bg-grow/20 text-grow-ink" : "bg-accent/10 text-accent-foreground",
        )}
      >
        {done ? "已答复" : "待答复"}
      </span>
    </CallRow>
  )
}

/** 其余工具(Read、Skill、MCP 等):工具名 + 关键入参摘要。 */
function ToolRow({ call, executing }: CallRowProps) {
  return (
    <CallRow call={call} executing={executing} title={call.use.text}>
      <Wrench className="size-3 shrink-0 text-muted-foreground" strokeWidth={1.75} />
      <span className="shrink-0 text-[11px] font-medium text-foreground/85">{call.use.tool || "工具"}</span>
      <span className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground">{call.use.text}</span>
    </CallRow>
  )
}

/** item_class -> 调用行(策略映射;未登记的类走通用工具行)。 */
const CALL_ROWS: Record<string, ComponentType<CallRowProps>> = {
  command_execution: CommandRow,
  file_change: FileRow,
  subagent: AgentRow,
  approval: ApprovalRow,
}

/** 思考行:「思考了 7s」;有正文才可展开。 */
function ThinkingRow({ step, durSec }: { step: TurnStep; durSec: number | null }) {
  const [open, setOpen] = useState(false)
  const detail = step.payload || step.text
  const label = durSec != null ? `思考了 ${fmtDur(durSec)}` : "思考"
  const head = (
    <>
      <Brain className="size-3 shrink-0 text-grow-ink/70" strokeWidth={1.75} />
      <span>{label}</span>
    </>
  )
  if (!detail) {
    return <li className="flex items-center gap-1.5 px-1 py-0.5 text-[11px] text-muted-foreground">{head}</li>
  }
  return (
    <li className="min-w-0">
      <button onClick={() => setOpen((v) => !v)} className={cn(ROW_BUTTON, "text-[11px] text-muted-foreground")}>
        {head}
        <span className="ml-auto shrink-0 opacity-60">{open ? "收起" : "详情"}</span>
      </button>
      {open && <DetailBlock text={detail} />}
    </li>
  )
}

/** 配不上调用的结果(调用在事件窗口外)或未知类型的步骤:原样一行,可看详情。 */
function StepRow({ step }: { step: TurnStep }) {
  const [open, setOpen] = useState(false)
  const label = step.tool || (step.kind === "tool_result" ? "输出" : step.kind)
  const detail = step.text || step.payload
  return (
    <li className="min-w-0">
      <button onClick={() => setOpen((v) => !v)} className={cn(ROW_BUTTON, "text-[11px] text-muted-foreground")}>
        <FileText className="size-3 shrink-0 text-muted-foreground/70" strokeWidth={1.75} />
        <span className="shrink-0 font-medium">{label}</span>
        <span className="min-w-0 truncate">{step.text}</span>
        {detail && <span className="ml-auto shrink-0 opacity-60">{open ? "收起" : "详情"}</span>}
      </button>
      {open && <DetailBlock text={detail} />}
    </li>
  )
}

function rowKey(row: GroupRow): string {
  if (row.type === "call") return `c-${row.call.use.seq}`
  return `${row.type === "thinking" ? "t" : "o"}-${row.step.seq}`
}

function GroupRowView({ row, executing }: { row: GroupRow; executing: boolean }) {
  if (row.type === "thinking") return <ThinkingRow step={row.step} durSec={row.durSec} />
  if (row.type === "other") return <StepRow step={row.step} />
  const Row = CALL_ROWS[row.call.cls] ?? ToolRow
  return <Row call={row.call} executing={executing} />
}

/** 工具组状态:有失败标红计数 > 有未完成(执行中脉冲,否则灰点)> 全部完成打勾。 */
function GroupMark({ item, executing }: { item: ToolsItem; executing: boolean }) {
  if (item.failed > 0) {
    return (
      <span className="ml-auto flex shrink-0 items-center gap-0.5 text-[11px] text-destructive">
        <XCircle className="size-3" />
        {item.failed} 个失败
      </span>
    )
  }
  if (item.pending > 0) {
    return (
      <span
        className={cn(
          "ml-auto size-1.5 shrink-0 rounded-full",
          executing ? "animate-pulse bg-primary" : "bg-muted-foreground/40",
        )}
        title={executing ? "进行中" : "未见完成事件"}
      />
    )
  }
  return <CheckCircle2 className="ml-auto size-3 shrink-0 text-grow-ink/70" />
}

/** 一组相邻的工具调用:一行汇总(「运行 3 条命令 · 改了 1 个文件」),展开见逐条调用。 */
function ToolGroup({ item, isLast, executing }: { item: ToolsItem; isLast: boolean; executing: boolean }) {
  const [open, toggle] = useDisclosure(executing && isLast)
  const summary = summaryText(item.counts) || `${item.rows.length} 步`
  return (
    <li className="min-w-0">
      <button
        onClick={toggle}
        aria-expanded={open}
        className={cn(ROW_BUTTON, "text-[12px] text-muted-foreground hover:text-foreground")}
      >
        <ChevronRight className={cn("size-3 shrink-0 transition-transform", open && "rotate-90")} />
        <Cog className="size-3 shrink-0" strokeWidth={1.75} />
        <span className="min-w-0 truncate">{summary}</span>
        <GroupMark item={item} executing={executing} />
      </button>
      {open && (
        <ol className="anim-fade mt-0.5 space-y-0.5 pl-4">
          {item.rows.map((row) => (
            <GroupRowView key={rowKey(row)} row={row} executing={executing} />
          ))}
        </ol>
      )}
    </li>
  )
}

function StoryItemView({ item, isLastTools, executing }: {
  item: StoryItem
  isLastTools: boolean
  executing: boolean
}) {
  if (item.type === "narration") {
    return (
      <li className="min-w-0">
        <Md text={item.text} className="text-[14px] leading-relaxed text-foreground/90" />
      </li>
    )
  }
  if (item.type === "thinking") return <ThinkingRow step={item.step} durSec={item.durSec} />
  if (item.type === "error") return <li className="text-[12px] text-destructive">{item.text}</li>
  return <ToolGroup item={item} isLast={isLastTools} executing={executing} />
}

/** 未传活性行(只读旁观页)时的默认活性:typing 点 +「执行中」。 */
function DefaultLive() {
  return (
    <span className="flex items-center gap-1 text-xs text-muted-foreground" aria-label="执行中">
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70" />
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:150ms]" />
      <span className="size-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:300ms]" />
      <span className="ml-1">执行中</span>
    </span>
  )
}

export interface TurnProcessProps {
  steps: TurnStep[]
  /** 轮的发起时刻(第一步思考时长的起点) */
  startAt?: string
  /** 最终回答:结束时末尾与它重合的话不再在过程里重复 */
  answer: string
  executing: boolean
  failed?: boolean
  /** 轮耗时(秒) */
  duration?: number
  changedFiles?: ChangedFile[]
  /** 执行中活性行(计时 + 任务提示);缺省退回 typing 点 */
  live?: ReactNode
  className?: string
}

/** 回答上方的过程:执行中实时铺开,结束后收成「已完成 8m56s · 汇总」一行,点开即完整过程。 */
export function TurnProcess({
  steps, startAt, answer, executing, failed, duration, changedFiles, live, className,
}: TurnProcessProps) {
  const items = useMemo(
    () => buildStory(steps, { startAt, done: !executing, answer }),
    [steps, startAt, executing, answer],
  )
  const [open, toggle] = useDisclosure(executing)
  if (!executing && items.length === 0) return null
  const counts = storyCounts(items)
  const summary = summaryText(changedFiles?.length ? { ...counts, files: changedFiles.length } : counts)
  const status = executing ? "" : `${failed ? "已中断" : "已完成"}${duration ? ` ${fmtDur(duration)}` : ""}`
  const label = [status, summary].filter(Boolean).join(" · ") || "过程"
  const lastTools = items.findLastIndex((item) => item.type === "tools")
  return (
    <div className={cn("min-w-0", className)}>
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        {items.length > 0 && (
          <button
            onClick={toggle}
            aria-expanded={open}
            title={changedFiles?.length ? changedFiles.map((f) => `${f.op}\t${f.path}`).join("\n") : undefined}
            className="flex min-w-0 items-center gap-1 rounded px-1 py-0.5 text-left text-[12px] text-muted-foreground transition-colors hover:bg-muted/50 hover:text-foreground active:bg-muted"
          >
            <ChevronRight className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")} />
            <span className="min-w-0 truncate tabular-nums">{label}</span>
          </button>
        )}
        {executing && (live ?? <DefaultLive />)}
      </div>
      {open && items.length > 0 && (
        <ol className="anim-fade mt-1.5 ml-2 space-y-1.5 border-l border-dashed border-border pl-3">
          {items.map((item, i) => (
            <StoryItemView key={item.key} item={item} isLastTools={i === lastTools} executing={executing} />
          ))}
        </ol>
      )}
    </div>
  )
}
