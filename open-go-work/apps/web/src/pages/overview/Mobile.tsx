/** 概览页移动版(<768px):纵向堆叠、触控目标≥40px、长文本折行截断;
 *  去多列网格与 hover 语义(hover→点按反馈),密度收紧。逻辑同源 ./shared。 */
import { ArrowRight, FolderOpen } from "lucide-react"
import { cn } from "@/lib/utils"
import { statusCaption, useVitals, vitalLamps, type OverviewProps } from "./shared"

/** 命脉灯条(移动版):单行折行,红灯直接亮文案(无 title 悬停)。 */
function VitalsBar() {
  const v = useVitals()
  const lamps = vitalLamps(v)
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {lamps.map((l) => (
        <span key={l.key} className="flex items-center gap-1 text-[11px]">
          <span
            className={cn(
              "size-2 shrink-0 rounded-full",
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

/** 概览移动版:状态头 + 单列统计块 + 项目列表 + 最近消息。 */
export function OverviewMobile({
  status,
  records,
  projects,
  onOpenProject,
  onOpenMessages,
}: OverviewProps) {
  const running = status?.state === "running"
  const stats = status?.stats

  return (
    <div className="space-y-6">
      {/* 状态头:灯 + 标题 + 命脉灯 + 状态行,纵向堆叠 */}
      <section className="space-y-1.5 border-b border-border pb-4">
        <div className="flex items-center gap-2">
          <span
            className={cn("size-2.5 shrink-0 rounded-full", running ? "bg-primary" : "bg-destructive")}
            style={running ? { boxShadow: "0 0 0 3px color-mix(in oklch, var(--primary) 18%, transparent)" } : undefined}
          />
          <h1 className="text-xl font-semibold tracking-tight">
            {status ? (running ? "一切正常" : "需要关注") : "连接中"}
          </h1>
        </div>
        <VitalsBar />
        <p className="text-[12px] leading-relaxed text-muted-foreground">
          <span className="break-all">{statusCaption(status)}</span>
        </p>
      </section>

      {/* 统计块:单列纵向,行式读数(标签左、数值右) */}
      <section className="divide-y divide-border rounded-lg border border-border bg-card">
        <StatRow label="收到" value={stats?.received} />
        <StatRow label="回复" value={stats?.replied} />
        <StatRow label="失败" value={stats?.failed} warn={(stats?.failed ?? 0) > 0} />
        <StatRow label="排队" value={status?.queue_size} />
        <StatRow label="项目" value={projects.length} />
      </section>

      {/* 项目列表:单列,整卡点按 */}
      <section>
        <div className="mb-2 flex items-baseline justify-between">
          <h2 className="text-sm font-medium text-muted-foreground">项目</h2>
          <span className="text-[11px] text-muted-foreground/70">微信发「#项目名 任务」直达</span>
        </div>
        {projects.length === 0 ? (
          <Empty>还没有项目;在微信给机器人发第一条消息会自动创建。</Empty>
        ) : (
          <div className="space-y-2">
            {projects.map((p) => (
              <button
                key={p.id}
                onClick={() => onOpenProject(p.id)}
                className="flex min-h-[44px] w-full items-center gap-2.5 rounded-lg border border-border bg-card px-3.5 py-2.5 text-left transition-colors active:border-primary/50 active:bg-accent/40"
              >
                <FolderOpen className="size-4 shrink-0 text-primary" strokeWidth={1.75} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate font-medium">{p.name}</span>
                    {p.current && (
                      <span className="shrink-0 rounded-sm bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary">
                        当前
                      </span>
                    )}
                  </span>
                  <span className="mt-0.5 flex gap-2.5 text-[11px] text-muted-foreground">
                    <span className="tabular-nums">包 {p.pack_count}</span>
                    <span>{p.has_session ? "会话进行中" : "无会话"}</span>
                  </span>
                </span>
                <ArrowRight className="size-3.5 shrink-0 text-muted-foreground/60" />
              </button>
            ))}
          </div>
        )}
      </section>

      {/* 最近消息预览:两行式——方向+发送人在上,正文截断在下 */}
      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-sm font-medium text-muted-foreground">最近消息</h2>
          <button
            className="-mr-1 min-h-[40px] px-1 text-xs text-primary active:opacity-60"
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
              <div key={m.record_id} className="min-h-[44px] px-3.5 py-2">
                <div className="flex items-baseline gap-2 text-[11px]">
                  <span
                    className={cn(
                      "shrink-0 border-l-2 pl-1.5",
                      m.direction === "in"
                        ? "border-primary text-primary"
                        : "border-border text-muted-foreground"
                    )}
                  >
                    {m.direction === "in" ? "入站" : "出站"}
                  </span>
                  <span className="ml-auto min-w-0 truncate text-muted-foreground">
                    {m.sender_name || m.sender.slice(0, 10)}
                  </span>
                </div>
                <p className="mt-0.5 truncate text-[13px] leading-snug text-foreground/85">
                  {m.text}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

/** 单列统计行:标签居左、数值居右,分隔线交给父级 divide-y。 */
function StatRow({
  label,
  value,
  warn = false,
}: {
  label: string
  value: number | undefined
  warn?: boolean
}) {
  return (
    <div className="flex min-h-[44px] items-center justify-between px-3.5 py-2.5">
      <span className="text-[12px] text-muted-foreground">{label}</span>
      <span className={cn("text-base font-semibold tabular-nums", warn && "text-destructive")}>
        {value ?? "–"}
      </span>
    </div>
  )
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-[12px] leading-relaxed text-muted-foreground">
      {children}
    </div>
  )
}
