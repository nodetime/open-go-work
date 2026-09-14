import { Card, CardContent } from "@/components/ui/card"
import type { StatusResponse } from "@/lib/api"
import { cn } from "@/lib/utils"

function Kpi({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-lg bg-muted p-2 text-center">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-xl font-bold tabular-nums">{value}</div>
    </div>
  )
}

export function StatusCard({ status }: { status: StatusResponse | null }) {
  const running = status?.state === "running"
  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex items-center gap-2 text-sm">
          <span
            className={cn(
              "inline-block size-2.5 rounded-full",
              running ? "bg-primary" : "bg-destructive"
            )}
          />
          <span className="font-medium">{status ? status.state : "连接中…"}</span>
          {status?.uptime_sec != null && (
            <span className="ml-auto text-xs text-muted-foreground">
              运行 {Math.round(status.uptime_sec / 60)} 分钟
            </span>
          )}
        </div>
        <div className="grid grid-cols-4 gap-2">
          <Kpi label="收到" value={status?.stats.received ?? "–"} />
          <Kpi label="已回复" value={status?.stats.replied ?? "–"} />
          <Kpi label="失败" value={status?.stats.failed ?? "–"} />
          <Kpi label="队列" value={status?.queue_size ?? "–"} />
        </div>
        {status?.last_error && (
          <p className="truncate text-xs text-destructive">{status.last_error}</p>
        )}
      </CardContent>
    </Card>
  )
}
