/**
 * 轻量 SVG 图表(dataviz 规范):2px 线 + 10% 面积水洗、横向条 ≤24px +
 * 4px 圆角数据端、热力单色阶、hairline 网格退后、tooltip 卡片必配动效。
 * 零图表依赖:纯 SVG + group-hover。
 */
import { useState, type ReactNode } from "react"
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

/** 折线图:多序列(categorical 固定序);2px 线 + hover 十字线 + 分序列 tooltip;
 * >=2 序列必带图例(规范),极值只标首序列免噪。 */
export function LineChart({
  points,
  series,
  height = 180,
}: {
  points: { date: string; [k: string]: number | string }[]
  series: { key: string; label: string }[]
  height?: number
}) {
  const W = 720
  const H = height
  const padL = 8
  const padB = 18
  const [hover, setHover] = useState<number | null>(null)
  const vals = points.flatMap((p) => series.map((s) => Number(p[s.key] ?? 0)))
  const max = Math.max(...vals, 1)
  const x = (i: number) => padL + (i * (W - padL * 2)) / Math.max(points.length - 1, 1)
  const y = (v: number) => (H - padB) * (1 - v / max) + 6
  return (
    <div>
      <div className="group relative">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="w-full"
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const rect = (e.target as SVGElement).closest("svg")!.getBoundingClientRect()
            const rel = ((e.clientX - rect.left) / rect.width) * W
            const i = Math.round(((rel - padL) / (W - padL * 2)) * (points.length - 1))
            setHover(Math.max(0, Math.min(points.length - 1, i)))
          }}
        >
          {[0.25, 0.5, 0.75].map((f) => (
            <line key={f} x1={padL} x2={W - padL} y1={y(max * f)} y2={y(max * f)}
              stroke="currentColor" className="text-border" strokeWidth="1" />
          ))}
          <line x1={padL} x2={W - padL} y1={H - padB + 6} y2={H - padB + 6}
            stroke="currentColor" className="text-border" strokeWidth="1" />
          {series.map((s, si) => {
            const path = points
              .map((p, i) => `${i ? "L" : "M"}${x(i)},${y(Number(p[s.key] ?? 0))}`)
              .join(" ")
            return (
              <path key={s.key} d={path} fill="none" stroke={SERIES[si % SERIES.length]}
                strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            )
          })}
          {points
            .filter((_, i) => i % 7 === points.length % 7 || i === points.length - 1)
            .map((_, k) => {
              const i = Math.min(points.length - 1, k * 7)
              return (
                <text key={i} x={x(i)} y={H - 4} textAnchor="middle" fontSize="9"
                  fill="currentColor" className="text-muted-foreground">
                  {points[i].date.slice(5)}
                </text>
              )
            })}
          {hover != null && (
            <>
              <line x1={x(hover)} x2={x(hover)} y1={6} y2={H - padB + 6}
                stroke="currentColor" className="text-muted-foreground" strokeWidth="1" />
              {series.map((s, si) => (
                <circle key={s.key} cx={x(hover)} cy={y(Number(points[hover][s.key] ?? 0))}
                  r="4" fill={SERIES[si % SERIES.length]}
                  stroke="var(--background, #fff)" strokeWidth="2" />
              ))}
            </>
          )}
        </svg>
        {hover != null && points[hover] && (
          <div
            className="pointer-events-none absolute top-0 rounded-md border border-border bg-card px-2.5 py-2 text-[11px] shadow-xl"
            style={{ left: `${(x(hover) / W) * 100}%`, transform: "translateX(-50%)" }}
          >
            <div className="mb-1 font-medium">{points[hover].date.slice(5)}</div>
            {series.map((s, si) => (
              <div key={s.key} className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-1.5">
                  <span className="inline-block size-2 rounded-full"
                    style={{ background: SERIES[si % SERIES.length] }} />
                  <span className="text-muted-foreground">{s.label}</span>
                </span>
                <span className="tabular-nums">
                  {Number(points[hover][s.key] ?? 0).toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
      {/* 图例:>=2 序列必带(规范) */}
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
        {series.map((s, si) => (
          <span key={s.key} className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <span className="inline-block h-0.5 w-3 rounded-full"
              style={{ background: SERIES[si % SERIES.length] }} />
            {s.label}
          </span>
        ))}
      </div>
    </div>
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
