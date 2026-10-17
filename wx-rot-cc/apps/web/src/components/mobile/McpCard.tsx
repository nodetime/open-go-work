import { useEffect, useState } from "react"
import { getKey } from "@/lib/api"
import { PlugZap } from "lucide-react"

/** 移动版 MCP 板块:窄屏优先——纵向堆叠、全折行、无横向表格,
 *  密度收紧(与 desktop 版同数据口,只分皮)。 */
interface McpServer {
  name: string
  title: string
  description: string
  transport: string
  status: "healthy" | "degraded"
  detail: string
  window_sec: number
  tools: { name: string; description: string }[]
}
interface McpInfo {
  servers: McpServer[]
  recent: { tool_name: string; kind: string; status: string; at: number | null }[]
}

export function McpCard() {
  const [info, setInfo] = useState<McpInfo | null>(null)
  useEffect(() => {
    fetch("/api/mcp", { headers: { "X-Admin-Key": getKey() } })
      .then((r) => (r.ok ? r.json() : null))
      .then(setInfo)
      .catch(() => setInfo(null))
  }, [])
  return (
    <section className="rounded-lg border border-border bg-card p-3.5">
      <div className="flex items-center gap-1.5">
        <PlugZap className="size-4 shrink-0 text-primary/80" strokeWidth={1.75} />
        <div className="text-sm font-medium">平台 MCP</div>
        <span className="ml-auto text-[10px] text-muted-foreground">
          数字员工 ↔ 平台
        </span>
      </div>
      {!info ? (
        <p className="mt-2 text-xs text-muted-foreground">加载中…</p>
      ) : (
        <div className="mt-2.5 space-y-2.5">
          {info.servers.map((sv) => (
            <div key={sv.name} className="rounded-md border border-border/70 p-2.5">
              <div className="flex items-center gap-1.5">
                <span className="text-xs font-medium text-primary">{sv.title}</span>
                <span
                  className={
                    "size-1.5 shrink-0 rounded-full " +
                    (sv.status === "healthy" ? "bg-emerald-500" : "bg-amber-500")
                  }
                />
                <span className="ml-auto shrink-0 text-[10px] text-muted-foreground/60">
                  {sv.window_sec}s
                </span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                {sv.description}
              </p>
              <p
                className={
                  "mt-1 break-all text-[10px] leading-relaxed " +
                  (sv.status === "healthy"
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-amber-600 dark:text-amber-400")
                }
              >
                {sv.detail}
              </p>
              <div className="mt-1.5 border-t border-dashed border-border pt-1.5">
                {sv.tools.map((t) => (
                  <p key={t.name} className="text-[11px] leading-relaxed">
                    <span className="font-mono break-all text-foreground/80">
                      {t.name}
                    </span>
                    <span className="ml-1 text-muted-foreground">{t.description}</span>
                  </p>
                ))}
              </div>
            </div>
          ))}
          {info.recent.length > 0 && (
            <div>
              <p className="text-[10px] font-medium text-muted-foreground/70">
                最近审批
              </p>
              {info.recent.slice(0, 3).map((r, i) => (
                <p key={i} className="flex flex-wrap items-baseline gap-x-1.5 text-[11px] text-muted-foreground">
                  <span className="break-all text-foreground/75">{r.tool_name}</span>
                  <span>[{r.kind}]</span>
                  <span>{r.status}</span>
                </p>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
