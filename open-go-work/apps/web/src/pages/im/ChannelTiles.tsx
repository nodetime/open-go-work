/** 通道摘要条:每个通道一格「名称 + 一行状态」,点开才展开完整卡片(一次一张)。
 *  折叠为默认,这样会话清单在首屏;未接入/异常的通道用醒目色提示,免得被收起后没人发现。 */
import type { ReactNode } from "react"
import type { ChannelSummary } from "@/lib/imModel"
import { cn } from "@/lib/utils"

const TONE_DOT: Record<ChannelSummary["tone"], string> = {
  ok: "bg-primary",
  warn: "bg-accent",
  bad: "bg-destructive",
  muted: "bg-muted-foreground/40",
}

export function ChannelTiles({
  summaries,
  openKey,
  onToggle,
  panels,
}: {
  summaries: ChannelSummary[]
  openKey: string | null
  onToggle: (key: string) => void
  panels: Record<string, ReactNode>
}) {
  return (
    <div>
      <div className="grid gap-2 sm:grid-cols-3">
        {summaries.map((s) => {
          const open = openKey === s.key
          return (
            <button
              key={s.key}
              type="button"
              aria-expanded={open}
              onClick={() => onToggle(s.key)}
              className={cn(
                "flex items-center gap-2.5 rounded-lg border px-3.5 py-2.5 text-left transition-colors",
                open ? "border-primary/50 bg-primary/10" : "border-border bg-card hover:bg-muted/60",
              )}
            >
              <span className={cn("size-2 shrink-0 rounded-full", TONE_DOT[s.tone])} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">{s.label}</span>
                <span className="block truncate text-xs text-muted-foreground">{s.text}</span>
              </span>
              <span className="shrink-0 text-xs text-muted-foreground">{open ? "收起" : "管理"}</span>
            </button>
          )
        })}
      </div>
      {openKey !== null && panels[openKey] != null && <div className="mt-3">{panels[openKey]}</div>}
    </div>
  )
}
