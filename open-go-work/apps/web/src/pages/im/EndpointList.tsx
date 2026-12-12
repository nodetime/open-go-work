/** 会话与群清单:渠道筛选 + 搜索 + 行列表。纯展示,数据与刷新由页面持有。 */
import { useMemo, useState } from "react"
import {
  channelCounts,
  channelLabel,
  endpointTitle,
  filterEndpoints,
  kindLabel,
  projectLabel,
  type ImEndpoint,
} from "@/lib/imModel"
import { cn } from "@/lib/utils"

const CHANNEL_ORDER = ["ilink", "feishu", "dingtalk"] as const

export function EndpointList({ endpoints, error }: { endpoints: ImEndpoint[] | null; error: string }) {
  const [channel, setChannel] = useState("all")
  const [query, setQuery] = useState("")
  const counts = useMemo(() => channelCounts(endpoints ?? []), [endpoints])
  const rows = useMemo(() => filterEndpoints(endpoints ?? [], channel, query), [endpoints, channel, query])

  if (endpoints === null && !error) {
    return <p className="text-xs text-muted-foreground">加载中…</p>
  }
  if (error && endpoints === null) {
    return (
      <p role="alert" className="text-xs text-destructive">
        会话清单加载失败:{error}
      </p>
    )
  }
  if (endpoints !== null && endpoints.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
        还没有会话。绑定上面任一通道后,给机器人发一条消息,或把它拉进群并 @ 它,这里就会出现。
      </p>
    )
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        {(["all", ...CHANNEL_ORDER] as const).map((key) => (
          <button
            key={key}
            type="button"
            aria-pressed={channel === key}
            onClick={() => setChannel(key)}
            className={cn(
              "rounded-full border px-2.5 py-1 text-xs transition-colors",
              channel === key ? "border-primary/50 bg-primary/10" : "border-border hover:bg-muted/60",
            )}
          >
            {key === "all" ? "全部" : channelLabel(key)} {counts[key] ?? 0}
          </button>
        ))}
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索名称、项目或 ID"
          aria-label="搜索会话"
          className="ml-auto h-8 min-w-[10rem] flex-1 rounded-md border border-input bg-background px-2.5 text-xs outline-none focus:border-primary/50 sm:max-w-[16rem] sm:flex-none"
        />
      </div>

      {rows.length === 0 ? (
        <p className="mt-3 text-xs text-muted-foreground">没有符合条件的会话</p>
      ) : (
        <ul className="mt-3 divide-y divide-border rounded-lg border border-border bg-card">
          {rows.map((e) => (
            <li key={e.sender} className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 px-3.5 py-2.5 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10.5px] font-medium">
                  {channelLabel(e.channel)}
                </span>
                <span className="truncate text-[13px] font-medium">{endpointTitle(e)}</span>
                <span className="shrink-0 text-muted-foreground">{kindLabel(e.kind)}</span>
              </div>
              <div className="text-right text-muted-foreground">{e.last_active ?? "暂无消息"}</div>
              <div className="col-span-2 text-muted-foreground">
                项目:
                <span className={cn(e.project ? "text-foreground" : "")}>{projectLabel(e)}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
