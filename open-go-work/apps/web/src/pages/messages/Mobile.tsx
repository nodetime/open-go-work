import { useState } from "react"
import type { MessageRecord } from "@/lib/api"
import { statsFrom, type StatsRow } from "@/features/messages/stats"
import { cn } from "@/lib/utils"
import {
  deliveryIcon,
  deliveryStateText,
  deliveryTitle,
  flowTone,
  fmtFlowTime,
  fmtFullTime,
  renameSender,
  useMessagesFlow,
  type MessagesPageProps,
} from "./shared"

/** 消息页·移动版:行式布局收紧——纵向堆叠、筛选改原生下拉(点按弹出),
 *  触控目标≥40px、长文本 truncate/break-all、active 替代 hover;
 *  入站/出站仍用左边线区分,不做聊天气泡;逻辑全在 shared。
 *  IA 六定稿:概览退役,统计条并入头部(移动版横向单行小数字)。 */
export function MessagesMobile({ status, records, onChanged }: MessagesPageProps) {
  const { direction, setDirection, list } = useMessagesFlow(records)

  return (
    <div className="space-y-3">
      <header className="space-y-2.5 border-b border-border pb-3">
        <h1 className="text-lg font-semibold tracking-tight">消息</h1>
        <StatsRowInline row={statsFrom(status)} />
        <div className="flex items-center gap-2">
          <p className="min-w-0 flex-1 truncate text-[12px] text-muted-foreground">
            人机双向全量流水,点一条展开全文
          </p>
          {/* 筛选下拉:原生 select,窄屏点按弹出,触控高度 40px */}
          <select
            value={direction}
            onChange={(e) => setDirection(e.target.value)}
            className="h-10 shrink-0 rounded-lg border border-border bg-card px-3 text-[13px] text-foreground"
            aria-label="按方向筛选"
          >
            <option value="">全部</option>
            <option value="in">入站</option>
            <option value="out">出站</option>
          </select>
        </div>
      </header>

      {list.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border px-4 py-12 text-center text-sm text-muted-foreground">
          这个方向还没有消息
        </div>
      ) : (
        <div className="space-y-1.5">
          {list.map((m) => (
            <FlowRow key={m.record_id} m={m} onRenamed={onChanged} />
          ))}
        </div>
      )}
    </div>
  )
}

/** 统计条·移动版:横向单行(数字+标签紧凑排),失败>0 标红;null 不渲染。 */
function StatsRowInline({ row }: { row: StatsRow | null }) {
  if (row == null) return null
  const items: [string, number, boolean][] = [
    ["收到", row.received, false],
    ["回复", row.replied, false],
    ["失败", row.failed, row.failed > 0],
    ["排队", row.queued, row.queued > 0],
  ]
  return (
    <div className="flex items-baseline gap-x-4 tabular-nums">
      {items.map(([label, value, warn]) => (
        <span key={label} className="flex items-baseline gap-1">
          <span className={cn("text-[15px] font-semibold", warn && "text-destructive")}>
            {value}
          </span>
          <span className="text-[11px] text-muted-foreground">{label}</span>
        </span>
      ))}
    </div>
  )
}

function FlowRow({ m, onRenamed }: { m: MessageRecord; onRenamed: () => void }) {
  const [open, setOpen] = useState(false)
  const tone = flowTone(m)
  const failed = m.status === "failed"

  return (
    <article
      className={cn(
        "cursor-pointer border-l-2 bg-card py-2 pl-3 pr-3 transition-colors active:bg-muted",
        "border border-y-0 border-r-0 border-border",
        tone === "in"
          ? "border-l-primary/70"
          : tone === "out-failed"
            ? "border-l-destructive/70"
            : "border-l-border"
      )}
      onClick={() => setOpen((v) => !v)}
    >
      <div className="flex items-center gap-x-2 text-[11px] text-muted-foreground">
        <span
          className={cn(
            "shrink-0 font-medium",
            tone === "in" ? "text-primary" : tone === "out-failed" ? "text-destructive" : ""
          )}
        >
          {m.direction === "in" ? "⇙" : "⇗"}
        </span>
        <span className="min-w-0 flex-1 truncate" title={m.sender}>
          {m.sender_name || m.sender}
        </span>
        {m.direction === "in" && (
          <button
            className="-mr-1.5 shrink-0 rounded-md px-2 text-[11px] text-muted-foreground min-h-10 active:text-primary"
            title="设置备注名"
            onClick={(e) => {
              e.stopPropagation()
              void renameSender(m, onRenamed)
            }}
          >
            改名
          </button>
        )}
      </div>
      {/* 元信息行:时间/时长/状态单独一行,不与联系人挤同一行 */}
      <div className="mt-0.5 flex items-center gap-x-2 text-[11px] text-muted-foreground tabular-nums">
        {m.created_at && (
          <span title={fmtFullTime(m.created_at)}>{fmtFlowTime(m.created_at)}</span>
        )}
        {m.duration_sec > 0 && <span>{m.duration_sec}s</span>}
        <span className={failed ? "text-destructive" : "text-primary/70"}>
          {m.status === "replied" ? "✓" : failed ? "✗" : m.status}
        </span>
      </div>
      {m.direction === "out" && m.deliveries.length > 0 && (
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px]">
          {m.deliveries.map((d, i) => (
            <span
              key={i}
              title={deliveryTitle(d)}
              className={cn(
                "inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 font-medium",
                d.status === "sent"
                  ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                  : "bg-destructive/10 text-destructive"
              )}
            >
              {deliveryIcon(d.channel)}
              {deliveryStateText(d.status)}
            </span>
          ))}
        </div>
      )}
      <p
        className={cn(
          "mt-1 whitespace-pre-wrap break-words text-[13px] leading-relaxed",
          !open && "line-clamp-2"
        )}
      >
        {m.text}
      </p>
      {open && m.detail && (
        <p className="mt-1.5 break-all border-t border-dashed border-border pt-1.5 font-mono text-[11px] text-muted-foreground">
          {m.detail}
        </p>
      )}
    </article>
  )
}
