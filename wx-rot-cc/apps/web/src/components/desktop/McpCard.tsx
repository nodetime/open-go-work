import { useEffect, useState } from "react"
import { getKey } from "@/lib/api"
import { PlugZap } from "lucide-react"

/** 设置页:平台 MCP 板块——挂给 CC 子进程的服务清单、工具与健康。
 *  现役 wxrot 热审批桥;扩展位(出站消息/外部 MCP 桥接)随体系生长。 */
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
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center gap-2">
        <PlugZap className="size-4 text-primary/80" strokeWidth={1.75} />
        <div className="text-sm font-medium">平台 MCP</div>
        <span className="text-[11px] text-muted-foreground">
          挂给 CC 的能力通道 · 数字员工 ↔ 平台
        </span>
      </div>
      {!info ? (
        <p className="mt-2 text-xs text-muted-foreground">加载中…</p>
      ) : (
        <div className="mt-3 space-y-3">
          {info.servers.map((sv) => (
            <div key={sv.name} className="rounded-md border border-border/70 p-3">
              <div className="flex items-center gap-2">
                <span
                  className="text-xs font-medium text-primary"
                  title={`工具全名 mcp__${sv.name}__approve`}
                >
                  {sv.title}
                </span>
                <span
                  className={
                    "size-1.5 rounded-full " +
                    (sv.status === "healthy" ? "bg-emerald-500" : "bg-amber-500")
                  }
                  title={sv.status === "healthy" ? "健康" : "降级"}
                />
                <span className="text-xs text-foreground/80">{sv.title}</span>
                <span className="ml-auto text-[10px] text-muted-foreground/60">
                  审批窗口 {sv.window_sec}s
                </span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                {sv.description}
              </p>
              <div className="mt-1.5 grid grid-cols-[56px_1fr] gap-y-0.5 text-[11px]">
                <span className="text-muted-foreground/60">通道</span>
                <span className="text-foreground/75">{sv.transport}</span>
                <span className="text-muted-foreground/60">状态</span>
                <span
                  className={
                    sv.status === "healthy"
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-amber-600 dark:text-amber-400"
                  }
                >
                  {sv.detail}
                </span>
              </div>
              <div className="mt-2 border-t border-dashed border-border pt-2">
                <p className="text-[10px] font-medium text-muted-foreground/70">工具</p>
                {sv.tools.map((t) => (
                  <p key={t.name} className="mt-0.5 text-[11px]">
                    <span className="font-mono text-foreground/80">{t.name}</span>
                    <span className="ml-1.5 text-muted-foreground">{t.description}</span>
                  </p>
                ))}
              </div>
            </div>
          ))}
          {info.recent.length > 0 && (
            <div>
              <p className="text-[10px] font-medium text-muted-foreground/70">
                最近审批(桥活着的实证)
              </p>
              {info.recent.map((r, i) => (
                <p key={i} className="mt-0.5 flex items-baseline gap-2 font-mono text-[11px] text-muted-foreground">
                  <span className="text-foreground/75">{r.tool_name}</span>
                  <span>[{r.kind}]</span>
                  <span
                    className={
                      r.status === "pending" ? "text-amber-600 dark:text-amber-400" : ""
                    }
                  >
                    {r.status}
                  </span>
                </p>
              ))}
            </div>
          )}
          <p className="text-[11px] leading-relaxed text-muted-foreground/70">
            CC 的每次权限请求、计划批准、向你的提问,都经此通道到对话页审批卡;
            断链或超时会自动拒绝(宁拒不悬),由两段式方案兜底。
          </p>
        </div>
      )}
    </section>
  )
}
