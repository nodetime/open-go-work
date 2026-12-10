/** 一键接入的进度与结果呈现:生长轨(8 步)、日志、结果标题、环境检查清单。
 *  视觉主角是左侧那条轨道:完成一步就往下「长」一截柠檬绿,正在做的那一步是呼吸的琥珀点——
 *  品牌里「浅绿 = 活着在干活,琥珀 = 干活中」的约定在这里落成一个看得懂的进度。 */
import { useEffect, useRef, useState } from "react"
import { ArrowDown, ChevronDown, X } from "lucide-react"
import { ENROLL_PROGRESS, type EnrollJobView, type ProgressStatus } from "@/lib/enrollJob"
import { STEP_HINTS, isNearBottom, summarizeProgress, type ResultHeadline } from "@/lib/enrollView"
import { gradeItem, sortAssessmentItems, type AssessmentGrade, type AssessmentItem } from "@/lib/machines"
import { cn } from "@/lib/utils"
import { CopyButton } from "./enrollKit"
import { GradeChip } from "./GradeChip"

// ------------------------------------------------------------------ 勾

export interface DrawnCheckProps {
  className?: string
}

/** 自绘的勾:pathLength=1 让描线动画与图标尺寸无关(lucide 的 path 拿不到长度) */
export function DrawnCheck({ className }: DrawnCheckProps) {
  return (
    <svg aria-hidden viewBox="0 0 16 16" fill="none" className={cn("anim-check-draw", className)}>
      <path d="M3.5 8.5 6.5 11.5 12.5 4.5" pathLength={1} stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

// ------------------------------------------------------------------ 生长轨

function StepNode({ status, index }: { status: ProgressStatus; index: number }) {
  if (status === "done") {
    return (
      <span className="anim-node-pop relative z-[1] flex size-5 items-center justify-center rounded-full bg-grow text-primary-foreground">
        <DrawnCheck className="size-3" />
      </span>
    )
  }
  if (status === "active") {
    return (
      <span className="anim-breathe relative z-[1] flex size-5 items-center justify-center rounded-full border-2 border-accent bg-card">
        <span className="size-2 rounded-full bg-accent" />
      </span>
    )
  }
  if (status === "failed") {
    return (
      <span className="anim-nudge relative z-[1] flex size-5 items-center justify-center rounded-full bg-destructive text-destructive-foreground">
        <X aria-hidden className="size-3" strokeWidth={3} />
      </span>
    )
  }
  return (
    <span className="relative z-[1] flex size-5 items-center justify-center rounded-full border border-border bg-card font-mono text-[10px] text-muted-foreground/80">
      {index + 1}
    </span>
  )
}

const STATUS_WORD: Record<ProgressStatus, string> = { done: "已完成", active: "进行中", failed: "出错", pending: "未开始" }

export interface StepTrackProps {
  statuses: readonly ProgressStatus[]
}

/** 进行中的竖向轨道:一步一行,当前步骤下方带一句说明 */
export function StepTrack({ statuses }: StepTrackProps) {
  return (
    <ol aria-label="接入进度" className="relative">
      {ENROLL_PROGRESS.map((row, index) => {
        const status = statuses[index] ?? "pending"
        const isLast = index === ENROLL_PROGRESS.length - 1
        return (
          <li key={row.key} aria-current={status === "active" ? "step" : undefined} className="relative flex gap-3">
            <div className="relative flex w-5 shrink-0 justify-center">
              {!isLast && (
                // 轨道段:灰底 + 柠檬绿填充,填充用 scaleY 从上往下长(只动 transform,不触发布局)
                <span aria-hidden className="absolute top-5 -bottom-0 w-0.5 overflow-hidden rounded-full bg-border">
                  <span
                    className={cn(
                      "block h-full origin-top bg-grow transition-transform duration-500 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
                      status === "done" ? "scale-y-100" : "scale-y-0",
                    )}
                  />
                </span>
              )}
              <StepNode status={status} index={index} />
            </div>
            <div className={cn("min-w-0 flex-1", isLast ? "pb-0" : "pb-3")}>
              <p
                className={cn(
                  "flex min-h-5 items-center text-[13px] leading-5 transition-colors",
                  status === "pending" && "text-muted-foreground",
                  status === "active" && "font-medium text-foreground",
                  status === "failed" && "font-medium text-destructive",
                )}
              >
                {row.label}
                <span className="sr-only">,{STATUS_WORD[status]}</span>
              </p>
              {status === "active" && (
                <p key={row.key} className="anim-fade mt-0.5 text-[12px] leading-snug text-muted-foreground">
                  {STEP_HINTS[row.key]}
                </p>
              )}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export interface StepStripProps {
  statuses: readonly ProgressStatus[]
  elapsed: string
}

const STRIP_SEGMENT: Record<ProgressStatus, string> = {
  done: "bg-grow",
  active: "bg-accent",
  failed: "bg-destructive",
  pending: "bg-border",
}

/** 终态时把竖轨收成一条细带:进度已不是重点,把位置让给结果与下一步 */
export function StepStrip({ statuses, elapsed }: StepStripProps) {
  const summary = summarizeProgress(statuses)
  const failedRow = summary.current >= 0 && statuses[summary.current] === "failed" ? ENROLL_PROGRESS[summary.current] : null
  const caption = failedRow
    ? `停在第 ${summary.current + 1} 步:${failedRow.label}`
    : summary.done === summary.total
      ? `${summary.total} 步全部完成`
      : `完成 ${summary.done} / ${summary.total} 步`
  return (
    <div className="anim-fade space-y-1.5">
      <div aria-hidden className="flex gap-1">
        {ENROLL_PROGRESS.map((row, index) => (
          <span key={row.key} title={row.label} className={cn("h-1.5 flex-1 rounded-full", STRIP_SEGMENT[statuses[index] ?? "pending"])} />
        ))}
      </div>
      <p className="flex justify-between gap-3 text-[12px] text-muted-foreground">
        <span>{caption}</span>
        <span className="tabular-nums">用时 {elapsed}</span>
      </p>
    </div>
  )
}

// ------------------------------------------------------------------ 日志

type LogLine = EnrollJobView["log"][number]

/** 安装脚本每步开头打印的标记(见设计文档 4.4 进度回传) */
const STEP_MARK = "OGW-STEP"

function LogLines({ lines, empty }: { lines: readonly LogLine[]; empty: string }) {
  if (lines.length === 0) return <p className="text-muted-foreground">{empty}</p>
  return (
    <>
      {lines.map((line) => (
        // 步骤标记行加深:长日志里一眼找到「从哪一步开始出的事」
        <div
          key={line.seq}
          className={cn("anim-line-in whitespace-pre-wrap break-all", line.text.startsWith(STEP_MARK) && "mt-1 font-medium text-grow-ink first:mt-0")}
        >
          {line.text}
        </div>
      ))}
    </>
  )
}

const LOG_BOX =
  "overflow-y-auto overscroll-contain rounded-lg border border-border/70 bg-paper px-3 py-2.5 font-mono text-[11.5px] leading-[1.65] text-foreground/80 " +
  "focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/30"

function logText(lines: readonly LogLine[]): string {
  return lines.map((line) => line.text).join("\n")
}

export interface LiveLogProps {
  lines: readonly LogLine[]
}

/** 进行中的日志:停在底部时跟随新行;用户上滑看旧行时不抢滚动,改为给一个「跳到最新」 */
export function LiveLog({ lines }: LiveLogProps) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [pinned, setPinned] = useState(true)
  const count = lines.length

  useEffect(() => {
    const box = boxRef.current
    if (box && pinned) box.scrollTop = box.scrollHeight
  }, [count, pinned])

  return (
    <section aria-label="接入日志" className="space-y-1.5">
      <div className="flex items-center justify-between">
        <h3 className="text-[12.5px] font-medium text-foreground/90">
          日志<span className="ml-1.5 font-normal tabular-nums text-muted-foreground">{count} 行</span>
        </h3>
        <CopyButton text={logText(lines)} label="复制全部日志" caption="复制" />
      </div>
      <div className="relative">
        <div
          ref={boxRef}
          role="log"
          aria-live="off"
          tabIndex={0}
          onScroll={(event) => setPinned(isNearBottom(event.currentTarget))}
          className={cn(LOG_BOX, "h-40 sm:h-44")}
        >
          <LogLines lines={lines} empty="正在连接…" />
        </div>
        {!pinned && (
          <button
            type="button"
            onClick={() => setPinned(true)}
            className="anim-fade absolute bottom-2 left-1/2 flex h-8 -translate-x-1/2 items-center gap-1 rounded-full border border-border bg-card px-3 text-[12px] text-foreground shadow-md transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35"
          >
            <ArrowDown aria-hidden className="size-3.5" />
            跳到最新
          </button>
        )}
      </div>
    </section>
  )
}

export interface TerminalLogProps {
  lines: readonly LogLine[]
  /** 失败时默认展开:日志是排查的第一手材料;成功时收起,别抢结果的位置 */
  defaultOpen: boolean
}

export function TerminalLog({ lines, defaultOpen }: TerminalLogProps) {
  const [open, setOpen] = useState(defaultOpen)
  const boxRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // 展开时直接看到最后几行:失败原因几乎总在末尾
    const box = boxRef.current
    if (box && open) box.scrollTop = box.scrollHeight
  }, [open])
  return (
    <section className="space-y-1.5">
      <div className="flex items-center justify-between">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
          className="-ml-1 flex h-10 items-center gap-1 rounded-md px-1 text-[12.5px] font-medium text-foreground/90 hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35 sm:h-8"
        >
          <ChevronDown aria-hidden className={cn("size-3.5 transition-transform duration-200 motion-reduce:transition-none", !open && "-rotate-90")} />
          日志<span className="font-normal tabular-nums text-muted-foreground">{lines.length} 行</span>
        </button>
        <CopyButton text={logText(lines)} label="复制全部日志" caption="复制" />
      </div>
      {open && (
        <div ref={boxRef} role="log" aria-live="off" tabIndex={0} className={cn(LOG_BOX, "anim-fade max-h-52")}>
          <LogLines lines={lines} empty="没有日志" />
        </div>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ 结果

const MEDALLION: Record<ResultHeadline["tone"], string> = {
  ok: "anim-settle-ripple bg-grow text-primary-foreground",
  bad: "anim-settle bg-destructive/12 text-destructive",
  muted: "anim-settle bg-muted text-muted-foreground",
}

export interface ResultBannerProps {
  headline: ResultHeadline
  /** 标题下一行:成功时是地址,失败时是服务端原话 */
  detail?: string
  /** 失败时的下一步说明 */
  hint?: string
}

export function ResultBanner({ headline, detail, hint }: ResultBannerProps) {
  return (
    <div className="anim-fade-up flex items-start gap-3" role={headline.tone === "bad" ? "alert" : "status"}>
      <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-full", MEDALLION[headline.tone])}>
        {headline.tone === "ok" ? (
          <DrawnCheck className="size-4.5" />
        ) : headline.tone === "bad" ? (
          <X aria-hidden className="size-4" strokeWidth={2.6} />
        ) : (
          <span className="h-0.5 w-3.5 rounded-full bg-current" />
        )}
      </span>
      <div className="min-w-0 flex-1 pt-1">
        <p className="text-[15px] font-semibold leading-snug text-foreground">{headline.title}</p>
        {detail && <p className="mt-0.5 break-words font-mono text-[12px] text-muted-foreground">{detail}</p>}
        {hint && <p className="mt-2 text-[13px] leading-relaxed text-foreground/85">{hint}</p>}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ 环境检查

function gradeCount(items: readonly AssessmentItem[], grade: AssessmentGrade): number {
  return items.filter((item) => gradeItem(item) === grade).length
}

function CheckRow({ item }: { item: AssessmentItem }) {
  const grade = gradeItem(item)
  return (
    <li className="flex items-start gap-2.5 py-2">
      <GradeChip grade={grade} />
      <div className="min-w-0 flex-1">
        <p className="break-words text-[13px] leading-5">
          <span className="font-mono text-[12px] text-foreground">{item.id}</span>
          {item.detail && <span className="ml-2 text-muted-foreground">{item.detail}</span>}
        </p>
        {!item.ok && item.fix && (
          <div className="mt-1.5 flex items-start gap-1 rounded-md border border-border/70 bg-paper py-1 pl-2.5 pr-1">
            <code className="min-w-0 flex-1 select-all break-all py-1 font-mono text-[11.5px] leading-relaxed text-foreground/85">{item.fix}</code>
            <CopyButton text={item.fix} label={`复制 ${item.id} 的修复命令`} />
          </div>
        )}
      </div>
    </li>
  )
}

export interface AssessmentListProps {
  items: readonly AssessmentItem[]
}

/** 失败与警告在前、每条修复命令可一键复制;全部通过的项默认折叠,问题多时不被淹没 */
export function AssessmentList({ items }: AssessmentListProps) {
  const sorted = sortAssessmentItems([...items])
  const failing = sorted.filter((item) => !item.ok)
  const passing = sorted.filter((item) => item.ok)
  const [showPassing, setShowPassing] = useState(failing.length === 0)
  const fail = gradeCount(items, "FAIL")
  const warn = gradeCount(items, "WARN")
  const summary = [fail > 0 && `${fail} 项不过`, warn > 0 && `${warn} 项需留意`, `${passing.length} 项通过`].filter(Boolean).join(",")
  return (
    <section aria-label="环境检查" className="space-y-1">
      <h3 className="flex items-baseline gap-2 text-[12.5px] font-medium text-foreground/90">
        环境检查<span className="font-normal text-muted-foreground">{summary}</span>
      </h3>
      <ul className="divide-y divide-border/70">
        {failing.map((item) => (
          <CheckRow key={item.id} item={item} />
        ))}
        {showPassing && passing.map((item) => <CheckRow key={item.id} item={item} />)}
      </ul>
      {!showPassing && passing.length > 0 && (
        <button
          type="button"
          onClick={() => setShowPassing(true)}
          className="flex h-10 items-center gap-1 rounded-md text-[12px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/35 sm:h-8"
        >
          <ChevronDown aria-hidden className="size-3.5" />
          另外 {passing.length} 项已通过
        </button>
      )}
    </section>
  )
}
