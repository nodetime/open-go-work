/** 概览页桌面版(≥768px):现有布局收编——仪表条横排、项目多列网格、
 *  消息预览行式列表;保留 hover 增强与 title 悬停提示。 */
import { ArrowRight, FolderOpen } from "lucide-react"
import { cn } from "@/lib/utils"
import { statusCaption, useVitals, vitalLamps, type OverviewProps } from "./shared"

/** 命脉灯条(桌面版):横排 + title 悬停看 OSS 详情。 */
function VitalsBar() {
  const v = useVitals()
  const lamps = vitalLamps(v)
  return (
    <div className="flex items-center gap-4">
      {lamps.map((l) => (
        <span key={l.key} className="flex items-center gap-1.5 text-[11px]" title={v?.oss.detail}>
          <span
            className={cn(
              "size-2 rounded-full",
              l.ok ? "bg-primary" : "bg-destructive animate-pulse"
            )}
          />
          <span className={l.ok ? "text-muted-foreground" : "font-medium text-destructive"}>
            {l.key} {l.ok ? "" : l.note}
          </span>
        </span>
      ))}
    </div>
  )
}

/** 概览桌面版:仪表条 + 项目网格 + 最近消息。控制台的第一眼。 */
export function OverviewDesktop({
  status,
  records,
  projects,
  onOpenProject,
  onOpenMessages,
}: OverviewProps) {
  const running = status?.state === "running"
  const stats = status?.stats

  return (
    <div className="space-y-8">
      {/* 仪表条:状态 + 指标,不套卡片,直接落在纸面上 */}
      <section className="flex flex-wrap items-end gap-x-8 gap-y-4 border-b border-border pb-6">
        <div>
          <div className="flex items-center gap-2">
            <span
              className={cn("size-2.5 rounded-full", running ? "bg-primary" : "bg-destructive")}
              style={running ? { boxShadow: "0 0 0 3px color-mix(in oklch, var(--primary) 18%, transparent)" } : undefined}
            />
            <h1 className="text-2xl font-semibold tracking-tight">
              {status ? (running ? "一切正常" : "需要关注") : "连接中"}
            </h1>
          </div>
          <div className="mt-1.5"><VitalsBar /></div>
          <p className="mt-1 text-[13px] text-muted-foreground">{statusCaption(status)}</p>
        </div>
        <div className="ml-auto flex divide-x divide-border text-center">
          <Metric label="收到" value={stats?.received} />
          <Metric label="回复" value={stats?.replied} />
          <Metric label="失败" value={stats?.failed} warn={(stats?.failed ?? 0) > 0} />
          <Metric label="排队" value={status?.queue_size} />
          <Metric label="项目" value={projects.length} />
        </div>
      </section>

      {/* 项目网格 */}
      <section>
        <SectionHead title="项目" hint="微信发「#项目名 任务」直达" />
        {projects.length === 0 ? (
          <Empty>还没有项目;在微信给机器人发第一条消息会自动创建。</Empty>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {projects.map((p) => (
              <button
                key={p.id}
                onClick={() => onOpenProject(p.id)}
                className="group rounded-lg border border-border bg-card p-4 text-left transition-colors hover:border-primary/50"
              >
                <div className="flex items-center gap-2">
                  <FolderOpen className="size-4 shrink-0 text-primary" strokeWidth={1.75} />
                  <span className="truncate font-medium">{p.name}</span>
                  {p.current && (
                    <span className="rounded-sm bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary">
                      当前
                    </span>
                  )}
                </div>
                <div className="mt-2.5 flex gap-3 text-[12px] text-muted-foreground">
                  <span className="tabular-nums">包 {p.pack_count}</span>
                  <span>{p.has_session ? "会话进行中" : "无会话"}</span>
                  <span className="ml-auto flex items-center gap-0.5 opacity-60 transition-opacity group-hover:opacity-100">
                    打开 <ArrowRight className="size-3" />
                  </span>
                </div>
              </button>
            ))}
          </div>
        )}
      </section>

      {/* 最近消息预览 */}
      <section>
        <div className="mb-3 flex items-baseline justify-between">
          <h2 className="text-sm font-medium text-muted-foreground">最近消息</h2>
          <button
            className="text-xs text-primary hover:underline"
            onClick={onOpenMessages}
          >
            全部消息
          </button>
        </div>
        {records.length === 0 ? (
          <Empty>还没有消息,私聊机器人发一条试试。</Empty>
        ) : (
          <div className="divide-y divide-border rounded-lg border border-border bg-card">
            {records.slice(0, 6).map((m) => (
              <div key={m.record_id} className="flex items-baseline gap-3 px-4 py-2.5 text-sm">
                <span
                  className={cn(
                    "shrink-0 border-l-2 pl-2 text-[11px]",
                    m.direction === "in"
                      ? "border-primary text-primary"
                      : "border-border text-muted-foreground"
                  )}
                >
                  {m.direction === "in" ? "入站" : "出站"}
                </span>
                <span className="min-w-0 flex-1 truncate text-foreground/85">{m.text}</span>
                <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                  {m.sender_name || m.sender.slice(0, 10)}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

function Metric({
  label,
  value,
  warn = false,
}: {
  label: string
  value: number | undefined
  warn?: boolean
}) {
  return (
    <div className="px-4 first:pl-0">
      <div className={cn("text-xl font-semibold tabular-nums", warn && "text-destructive")}>
        {value ?? "–"}
      </div>
      <div className="mt-0.5 text-[11px] text-muted-foreground">{label}</div>
    </div>
  )
}

function SectionHead({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="mb-3 flex items-baseline justify-between">
      <h2 className="text-sm font-medium text-muted-foreground">{title}</h2>
      {hint && <span className="text-[11px] text-muted-foreground/70">{hint}</span>}
    </div>
  )
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-border px-6 py-10 text-center text-[13px] text-muted-foreground">
      {children}
    </div>
  )
}
