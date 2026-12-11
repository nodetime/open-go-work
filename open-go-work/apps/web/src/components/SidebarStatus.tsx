/** 侧栏底部状态胶囊:把「机器人在线 + 各通道灯」收成一句话,点开看逐项明细。
 *  取代旧版常驻的三行红字——异常仍然可见(胶囊变色),但不再占一块地方。 */
import { useEffect, useRef, useState } from "react"
import { statusSummary } from "@/lib/sidebarModel"
import { cn } from "@/lib/utils"

export interface StatusLamp {
  key: string
  ok: boolean
  note: string
}

const TONE_DOT = {
  ok: "bg-grow",
  warn: "bg-accent",
  bad: "bg-destructive",
  muted: "bg-sidebar-muted/50",
} as const

export function SidebarStatus({
  botRunning,
  uptimeText,
  lamps,
}: {
  /** null = 还在连接 */
  botRunning: boolean | null
  uptimeText?: string
  lamps: StatusLamp[]
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement | null>(null)
  const summary = statusSummary({ botRunning, lamps })

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener("mousedown", onDown)
    return () => document.removeEventListener("mousedown", onDown)
  }, [open])

  return (
    <div ref={ref} className="relative border-t border-white/10 px-2.5 py-2">
      {open && (
        <div role="status" className="absolute inset-x-2.5 bottom-12 z-30 space-y-1.5 rounded-lg border border-white/10 bg-[#12200d] p-2.5 text-[12px] shadow-xl">
          <div className="flex items-center gap-2">
            <span className={cn("size-1.5 rounded-full", botRunning ? "bg-grow" : "bg-destructive")} />
            <span>{botRunning === null ? "连接中" : botRunning ? "机器人在线" : "机器人离线"}</span>
            {uptimeText && <span className="ml-auto text-sidebar-muted tabular-nums">已运行 {uptimeText}</span>}
          </div>
          {lamps.map((l) => (
            <div key={l.key} className="flex items-center gap-2" title={l.note}>
              <span className={cn("size-1.5 rounded-full", l.ok ? "bg-grow" : "bg-destructive")} />
              <span className={l.ok ? undefined : "text-destructive"}>{l.key}</span>
              {!l.ok && <span className="ml-auto text-sidebar-muted">{l.note}</span>}
            </div>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 rounded-lg border border-white/10 bg-black/20 px-2.5 py-1.5 text-[12px] text-sidebar-foreground transition-colors hover:bg-black/30"
      >
        <span className={cn("size-1.5 rounded-full", TONE_DOT[summary.tone])} />
        {summary.label}
        <span className="ml-auto text-[11px] text-sidebar-muted">详情</span>
      </button>
    </div>
  )
}
