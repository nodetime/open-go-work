/**
 * 轻量 SVG 图表(dataviz 规范):2px 线 + 10% 面积水洗、横向条 ≤24px +
 * 4px 圆角数据端、热力单色阶、hairline 网格退后、tooltip 卡片必配动效。
 * 零图表依赖:纯 SVG + group-hover。
 */
import { type ReactNode } from "react"
import {
  CartesianGrid,
  Legend,
  Line as RLine,
  LineChart as RLineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"
import { cn } from "@/lib/utils"

/** categorical 固定序(dataviz 参考色板 light);第 n 个实体永远第 n 个色。 */
export const SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#4a3aa7"]

/** sequential 单色阶(热力,同一蓝由浅入深;0 值用表面灰)。 */
const HEAT = ["#dbe7f5", "#b3cdf0", "#7fa9e4", "#4a85d9", "#2a63b8"]

/** hover 卡片:统一弹出层(150ms 上浮淡入);内容排版由调用方给。 */
export function Tip({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 w-max max-w-64 -translate-x-1/2 translate-y-1 rounded-lg border border-border bg-card px-3 py-2 text-left text-[11px] leading-relaxed text-foreground opacity-0 shadow-xl transition-all duration-150 group-hover/tip:translate-y-0 group-hover/tip:opacity-100",
        className
      )}
    >
      {children}
    </span>
  )
}

function fmtM(n: number): string {
  if (n < 1000) return `${n}`
  if (n < 1_000_000) return `${(n / 1000).toFixed(1)}k`
  return `${(n / 1_000_000).toFixed(1)}m`
}

/** 折线图(Recharts):多序列平滑曲线 + 入场动画 + 十字线 tooltip + 图例。
 * props 与旧手绘版一致(points/series),规范不变:2px 线、categorical 固定序、
 * tooltip 带色点与数值、网格 hairline 退后。 */
export function LineChart({
  points,
  series,
  height = 200,
}: {
  points: { date: string; [k: string]: number | string }[]
  series: { key: string; label: string }[]
  height?: number
}) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <RLineChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="var(--border)" strokeDasharray="0" vertical={false} />
        <XAxis
          dataKey="date"
          tickFormatter={(d: string) => d.slice(5)}
          tick={{ fontSize: 10, fill: "var(--muted-foreground)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          minTickGap={24}
        />
        <YAxis
          tick={{ fontSize: 10, fill: "var(--muted-foreground)" }}
          axisLine={false}
          tickLine={false}
          width={44}
          tickFormatter={(v: number) => fmtM(v)}
        />
        <Tooltip
          contentStyle={{
            background: "var(--card)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            fontSize: 11,
            boxShadow: "0 8px 24px rgb(0 0 0 / 0.12)",
          }}
          labelStyle={{ fontWeight: 600, marginBottom: 4 }}
          formatter={(value, name) => [Number(value ?? 0).toLocaleString(), name as string]}
        />
        <Legend
          iconType="plainline"
          iconSize={14}
          wrapperStyle={{ fontSize: 11, color: "var(--muted-foreground)" }}
        />
        {series.map((s, si) => (
          <RLine
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.label}
            stroke={SERIES[si % SERIES.length]}
            strokeWidth={2}
            dot={false}
            activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--card)" }}
            animationDuration={600}
          />
        ))}
      </RLineChart>
    </ResponsiveContainer>
  )
}

/** 横向条形图:项目对比;categorical 固定序,条厚 ≤24px,右端 4px 圆角。 */
export function BarList({
  items,
  onPick,
  activeKey,
}: {
  items: { key: string; label: string; value: number }[]
  onPick?: (key: string) => void
  activeKey?: string
}) {
  const max = Math.max(...items.map((i) => i.value), 1)
  return (
    <div className="space-y-2.5">
      {items.map((it, i) => (
        <button
          key={it.key}
          className="group/tip relative block w-full text-left"
          onClick={() => onPick?.(it.key)}
        >
          <div className="mb-0.5 flex items-baseline justify-between text-[11px]">
            <span className={cn("truncate", activeKey === it.key ? "font-medium text-primary" : "text-foreground/80")}>
              {it.label}
            </span>
            <span className="ml-2 shrink-0 tabular-nums text-muted-foreground">{fmtM(it.value)}</span>
          </div>
          <div className="h-4 w-full overflow-hidden rounded-r rounded-l-sm bg-muted/60">
            <div
              className="h-full rounded-r transition-[width] duration-500"
              style={{
                width: `${Math.max((it.value / max) * 100, it.value > 0 ? 2 : 0)}%`,
                background: SERIES[i % SERIES.length],
              }}
            />
          </div>
          <Tip>
            <span className="font-medium">{it.label}</span>
            <br />
            {it.value.toLocaleString()} tokens
          </Tip>
        </button>
      ))}
    </div>
  )
}

/** 热力图:近 N 天 x 24 小时;sequential 蓝,格子 2px 间隔。 */
export function Heatmap({ cells }: { cells: { date: string; hour: number; total: number }[] }) {
  const map = new Map(cells.map((c) => [`${c.date}|${c.hour}`, c.total]))
  const days = [...new Set(cells.map((c) => c.date))].sort().slice(-28)
  const max = Math.max(...cells.map((c) => c.total), 1)
  const level = (v: number) => (v <= 0 ? -1 : Math.min(4, Math.floor((v / max) * 5)))
  return (
    <div className="overflow-x-auto">
      <div className="min-w-[560px]">
        <div className="space-y-[3px]">
          {days.map((d) => (
            <div key={d} className="flex items-center gap-[3px]">
              <span className="w-10 shrink-0 text-right text-[9px] tabular-nums text-muted-foreground">
                {d.slice(5)}
              </span>
              {Array.from({ length: 24 }, (_, h) => {
                const v = map.get(`${d}|${h}`) ?? 0
                const lv = level(v)
                return (
                  <div key={h} className="group/tip relative">
                    <div
                      className="size-[13px] rounded-[3px] transition-transform duration-100 hover:scale-125"
                      style={{ background: lv < 0 ? "var(--muted)" : HEAT[lv] }}
                    />
                    <Tip>
                      {d.slice(5)} {String(h).padStart(2, "0")}:00
                      <br />
                      {v > 0 ? `${v.toLocaleString()} tokens` : "无请求"}
                    </Tip>
                  </div>
                )
              })}
            </div>
          ))}
        </div>
        <div className="mt-2 flex items-center gap-1 pl-[46px] text-[9px] text-muted-foreground">
          <span className="mr-1">0</span>
          {HEAT.map((c) => (
            <span key={c} className="size-[10px] rounded-[2px]" style={{ background: c }} />
          ))}
          <span className="ml-1">{fmtM(max)}</span>
          <span className="ml-4">小时 →</span>
        </div>
      </div>
    </div>
  )
}
