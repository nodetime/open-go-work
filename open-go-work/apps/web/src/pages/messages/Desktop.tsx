import { useState } from "react"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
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

/** 消息页·桌面版:现有布局收编——双向流水的电报式呈现,
 *  入站/出站用左边线区分,不做聊天气泡;逻辑全在 shared,此处只做渲染。
 *  IA 六定稿:概览退役,统计条并入头部(纸面直落一行,不套卡片)。 */
export function MessagesDesktop({ status, records, onChanged }: MessagesPageProps) {
  const { direction, setDirection, list } = useMessagesFlow(records)

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">消息</h1>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            人机双向全量流水,点击任意一条展开全文
          </p>
          <StatsBar row={statsFrom(status)} />
        </div>
        <Tabs value={direction} onValueChange={setDirection}>
          <TabsList>
            <TabsTrigger value="">全部</TabsTrigger>
            <TabsTrigger value="in">入站</TabsTrigger>
            <TabsTrigger value="out">出站</TabsTrigger>
          </TabsList>
        </Tabs>
      </header>

      {list.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
          这个方向还没有消息
        </div>
      ) : (
        <div className="space-y-2">
          {list.map((m) => (
            <TelegraphRow key={m.record_id} m={m} onRenamed={onChanged} />
          ))}
        </div>
      )}
    </div>
  )
}

/** 统计条(概览退役迁入):四数纸面直落,失败>0 标红;row 为 null 不渲染。 */
function StatsBar({ row }: { row: StatsRow | null }) {
  if (row == null) return null
  const items: [string, number, boolean][] = [
    ["收到", row.received, false],
    ["回复", row.replied, false],
    ["失败", row.failed, row.failed > 0],
    ["排队", row.queued, row.queued > 0],
  ]
  return (
    <div className="mt-2.5 flex divide-x divide-border text-center">
      {items.map(([label, value, warn], i) => (
        <div key={label} className={cn("px-4", i === 0 && "pl-0")}>
          <div className={cn("text-base font-semibold tabular-nums", warn && "text-destructive")}>
            {value}
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">{label}</div>
        </div>
      ))}
    </div>
  )
}

function TelegraphRow({ m, onRenamed }: { m: MessageRecord; onRenamed: () => void }) {
  const [open, setOpen] = useState(false)
  const tone = flowTone(m)
  const failed = m.status === "failed"

  return (
    <article
      className={cn(
        "cursor-pointer border-l-2 bg-card py-2.5 pl-4 pr-4 transition-colors",
        "border border-y-0 border-r-0 border-border",
        m.direction === "out" && "ml-6 sm:ml-10",
        tone === "in"
          ? "border-l-primary/70"
          : tone === "out-failed"
            ? "border-l-destructive/70"
            : "border-l-border",
        "hover:bg-muted/50 active:bg-muted"
      )}
      onClick={() => setOpen((v) => !v)}
    >
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground">
        <span
          className={cn(
            "font-medium",
            tone === "in" ? "text-primary" : tone === "out-failed" ? "text-destructive" : ""
          )}
        >
          {m.direction === "in" ? "⇙ 入站" : "⇗ 出站"}
        </span>
        <span className="max-w-36 truncate" title={m.sender}>
          {m.sender_name || m.sender}
        </span>
        {m.direction === "in" && (
          <button
            className="-mx-1 rounded px-1.5 py-1 hover:text-primary"
            title="设置备注名"
            onClick={(e) => {
              e.stopPropagation()
              void renameSender(m, onRenamed)
            }}
          >
            改名
          </button>
        )}
        <span className="ml-auto flex items-center gap-2.5 tabular-nums">
          {m.created_at && (
            <span title={fmtFullTime(m.created_at)}>{fmtFlowTime(m.created_at)}</span>
          )}
          {m.duration_sec > 0 && <span>{m.duration_sec}s</span>}
          <span className={failed ? "text-destructive" : "text-primary/70"}>
            {m.status === "replied" ? "✓" : failed ? "✗" : m.status}
          </span>
        </span>
      </div>
      {m.direction === "out" && m.deliveries.length > 0 && (
        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10px]">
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
          "mt-1 whitespace-pre-wrap break-words text-sm leading-relaxed",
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
