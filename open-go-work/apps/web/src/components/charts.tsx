/**
 * 轻量 SVG 图表(dataviz 规范):2px 线 + 10% 面积水洗、横向条 ≤24px +
 * 4px 圆角数据端、热力单色阶、hairline 网格退后、tooltip 卡片必配动效。
 * 零图表依赖:纯 SVG + group-hover。
 */
import { type ReactNode, useEffect, useMemo, useState } from "react"
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line as RLine,
  LineChart as RLineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  usePlotArea,
  useXAxisScale,
  useYAxisScale,
  XAxis,
  YAxis,
} from "recharts"
import {
  clampLabelX,
  dedupeMarks,
  donutSlices,
  fmtCompact,
  isSoloDonut,
  labelRows,
  markLabel,
  type DedupedMark,
} from "@/lib/chartData"
import type { LatencyHistogram } from "@/lib/usageApi"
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
  if (n < 1_000_000_000) return `${(n / 1_000_000).toFixed(1)}m`
  return `${(n / 1_000_000_000).toFixed(2)}b`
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

/** 环图(2026-12-06 用量页丰富化):部分-整体「一眼看占比」。
 *  规范要点:扇区间 2px 留白(靠留白分隔,不描边);图例必带名字+占比+数值
 *  (SERIES 色板对比度 WARN 的 relief 条件——不许只靠色块辨认);文字用文本
 *  色,不穿序列色。切片合并规则在 lib/chartData.donutSlices(已单测)。 */
export function Donut({
  slices,
  order,
  centerLabel,
  height = 190,
  minPct = 1,
}: {
  slices: { name: string; value: number }[]
  /** 实体的全量登记序(配色稳定性依赖它):同一名字永远同一色,不随筛选变 */
  order: readonly string[]
  /** 环心小字(读数下方,如「按模型」) */
  centerLabel?: string
  height?: number
  /** 独立成片的最小占比(%);细于它的折进「其他」 */
  minPct?: number
}) {
  const total = slices.reduce((a, s) => a + s.value, 0)
  const rows = donutSlices(slices, order, SERIES, minPct)
  if (rows.length === 0) {
    return <p className="py-10 text-center text-sm text-muted-foreground">还没有用量记录</p>
  }
  // 独占 → 大字(判定规则与理由在 lib/chartData.isSoloDonut,已单测)
  const realRows = rows.filter((r) => !r.merged)
  if (isSoloDonut(rows)) {
    const only = realRows[0]
    const restRow = rows.find((r) => r.merged)
    return (
      <div className="flex flex-col items-center justify-center py-6" style={{ height }}>
        <div className="text-2xl font-semibold tabular-nums tracking-tight">
          {only ? `${only.pct >= 99.95 ? only.pct.toFixed(2) : only.pct.toFixed(1)}%` : "—"}
        </div>
        <div className="mt-1 flex items-center gap-1.5 text-[12px] text-muted-foreground">
          {only && <span className="inline-block size-2 rounded-sm" style={{ background: only.color }} />}
          <span>{only?.name ?? "无数据"} 独占</span>
        </div>
        <div className="mt-0.5 text-[11px] text-muted-foreground/70">
          {only ? `${fmtCompact(only.value)} tokens` : ""}
        </div>
        {/* 被并走的细片如实列出(不藏):读者要知道「还有谁,多小」 */}
        {restRow && (
          <div className="mt-2 max-w-full px-3 text-center text-[10px] leading-relaxed text-muted-foreground/70">
            {restRow.name} 合计 {fmtCompact(restRow.value)} tokens({restRow.pct.toFixed(3)}%)
          </div>
        )}
      </div>
    )
  }
  return (
    <div className="flex flex-col items-center gap-3">
      <div className="relative w-full" style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={rows}
              dataKey="value"
              nameKey="name"
              innerRadius="62%"
              outerRadius="92%"
              paddingAngle={2}
              cornerRadius={3}
              startAngle={90}
              endAngle={-270}
              stroke="var(--card)"
              strokeWidth={2}
              animationDuration={600}
            >
              {rows.map((r) => (
                <Cell
                  key={r.name}
                  fill={r.color}
                  className="cursor-pointer transition-opacity duration-150 hover:opacity-80"
                />
              ))}
            </Pie>
            <Tooltip
              contentStyle={{
                background: "var(--card)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                fontSize: 11,
                boxShadow: "0 8px 24px rgb(0 0 0 / 0.12)",
              }}
              formatter={(value, name) => [
                `${Number(value ?? 0).toLocaleString()} tokens(${(((Number(value) / total) * 100)).toFixed(2)}%)`,
                name as string,
              ]}
            />
          </PieChart>
        </ResponsiveContainer>
        {/* 环心读数:总量压在环洞正中 */}
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <div className="text-lg font-semibold tabular-nums tracking-tight">{fmtCompact(total)}</div>
          <div className="text-[11px] text-muted-foreground">{centerLabel ?? "tokens"}</div>
        </div>
      </div>
      <div className="w-full space-y-1.5">
        {rows.map((r) => (
          <div key={r.name} className="flex items-center gap-2 text-[12px]">
            <span className="inline-block size-2 shrink-0 rounded-sm" style={{ background: r.color }} />
            <span className="min-w-0 flex-1 truncate text-foreground/80">{r.name}</span>
            <span className="shrink-0 tabular-nums text-muted-foreground">
              {r.pct >= 1 ? r.pct.toFixed(1) : r.pct.toFixed(2)}%
            </span>
            <span className="w-16 shrink-0 text-right tabular-nums text-foreground">
              {fmtCompact(r.value)}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

/** 细条分段图(2026-12-06):一个整体按比例分块,一行说完。四维构成用——
 *  生产实测「缓存读 96.6%」的分布画饼图是两片大饼(反模式),细条更诚实。 */
export function SegBar({
  parts,
  height = 12,
}: {
  parts: { name: string; value: number }[]
  height?: number
}) {
  const total = parts.reduce((a, p) => a + p.value, 0)
  const rows = parts.filter((p) => p.value > 0)
  if (total <= 0 || rows.length === 0) {
    return <p className="py-6 text-center text-sm text-muted-foreground">还没有用量记录</p>
  }
  return (
    <div>
      <div className="flex w-full overflow-hidden rounded-full" style={{ height, gap: 2 }}>
        {rows.map((p, i) => (
          <div
            key={p.name}
            className="h-full transition-[width] duration-500 group/tip relative first:rounded-l-full last:rounded-r-full"
            style={{ width: `${(p.value / total) * 100}%`, background: SERIES[i % SERIES.length] }}
          >
            <Tip>
              <span className="font-medium">{p.name}</span>
              <br />
              {p.value.toLocaleString()} tokens · {((p.value / total) * 100).toFixed(2)}%
            </Tip>
          </div>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px]">
        {rows.map((p, i) => (
          <span key={p.name} className="flex items-center gap-1.5">
            <span className="inline-block size-2 shrink-0 rounded-sm" style={{ background: SERIES[i % SERIES.length] }} />
            <span className="text-foreground/80">{p.name}</span>
            <span className="tabular-nums text-muted-foreground">
              {((p.value / total) * 100).toFixed(p.value / total < 0.01 ? 2 : 1)}%
            </span>
            <span className="tabular-nums text-foreground">{fmtM(p.value)}</span>
          </span>
        ))}
      </div>
    </div>
  )
}
/** 分位标签行高(px):PercentileMarks 画标签与 HistChart 算 margin.top 共用。 */
const MARK_ROW_H = 17

/** 把绘图区真实宽度报给父层。recharts 的 plot area 只有图表上下文里拿得到,
 *  而父层要在 BarChart 外面用它算「标签错几行 → margin.top 留多少」。
 *  不用容器宽估算:估少了标签叠字,估多了白留白。 */
function PlotWidthReporter({ onWidth }: { onWidth: (w: number) => void }) {
  const plot = usePlotArea()
  const w = plot?.width ?? 0
  useEffect(() => {
    if (w > 0) onWidth(w)
  }, [w, onWidth])
  return null
}

/** 分位参考线层(直方图):每个分位一条竖线 + 顶部标签。
 *
 * 为什么不用 recharts 的 ReferenceLine(2026-12-06 截图多轮实锤):它的线
 * 从轴顶画到底、标签压柱子,且标签位置不可控——相邻桶的「P95 3m10s」
 * 「P99 23m22s」直接叠在一起。改为自己画:标签放在绘图区上方的 margin 里、
 * 按 lib/chartData.labelRows 错行(按像素判碰撞,已单测);竖线从「该桶
 * 柱顶」画到标签行,只占柱子上方的空域。
 *
 * 坐标系(recharts 3.10 实测量得):xScale/yScale/usePlotArea 同为相对图表
 * 容器的像素。类目轴 xScale(label) 默认给带宽左边缘,要中心须传
 * { position: "middle" }(实测差半个带宽)。 */
function PercentileMarks({
  marks,
  buckets,
  counts,
  rows,
}: {
  marks: DedupedMark[]
  buckets: { label: string; count: number }[]
  counts: number[]
  /** 父层用同一个 labelRows 算好的错行(与预留的 margin 行数必然一致) */
  rows: number[]
}) {
  const xScale = useXAxisScale()
  const yScale = useYAxisScale()
  const plot = usePlotArea()
  if (!xScale || !yScale || !plot || marks.length === 0) return null
  // 标签行贴在绘图区顶的上方:行 0 最低,行号越大越靠上
  const rowY = (r: number) => plot.y - 6 - r * MARK_ROW_H
  const right = plot.x + plot.width
  return (
    <g className="pointer-events-none">
      {marks.map((m, i) => {
        const cx = xScale(buckets[m.bucket]?.label, { position: "middle" })
        if (cx == null || !Number.isFinite(cx)) return null
        const { text, width } = markLabel(m)
        // 首尾桶的标签居中会伸出图外被裁 → 中心 x 钳制在绘图区内
        const tx = clampLabelX(cx, width / 2, plot.x, right)
        const yLabel = rowY(rows[i] ?? 0)
        // 线:从该桶柱顶上方 3px,画到本标签行正下方(穿过绘图区顶进入
        // margin)。柱子越矮线越长——如实连接标签与它指的那根柱。
        const barTop = yScale(counts[m.bucket] ?? 0) ?? plot.y
        const y1 = barTop - 3
        const y2 = yLabel + 3
        return (
          <g key={m.label}>
            {y1 - y2 > 0 && (
              <line
                x1={cx} x2={cx} y1={y1} y2={y2}
                stroke="var(--muted-foreground)" strokeWidth={1} strokeDasharray="3 2"
              />
            )}
            <text x={tx} y={yLabel} textAnchor="middle" fontSize={10} fill="var(--foreground)">
              {text}
            </text>
          </g>
        )
      })}
    </g>
  )
}

/** 时序直方图(2026-12-06):对数分桶柱 + P50/P95/P99 参考线。
 *  桶是服务端算好的(对数等宽,尾部到 30 分钟);落桶/去重/错行/边缘钳制
 *  在 lib/chartData(已单测)。对数桶轴上画不出精确 x 坐标,参考线标在
 *  分位值「所在桶」的柱顶上方;同桶的几条合并成一个标签(写全各自的原值)。 */
export function HistChart({
  hist,
  color = SERIES[0],
  height = 210,
}: {
  hist: LatencyHistogram
  color?: string
  height?: number
}) {
  const marks = useMemo(
    () =>
      dedupeMarks(
        [
          { label: "P50", ms: hist.p50_ms },
          { label: "P95", ms: hist.p95_ms },
          { label: "P99", ms: hist.p99_ms },
        ],
        hist.buckets,
      ),
    [hist],
  )
  const [plotW, setPlotW] = useState(0)
  const n = Math.max(hist.buckets.length, 1)
  // 首帧还没量到绘图区宽度:按每桶 18px 的窄图估(标签各占一行,宁多留白)
  const bucketPx = (plotW > 0 ? plotW : n * 18) / n
  // labelRows 只在这里算一次;行数(margin 预留)与标签绘制共用同一份输出
  const rowOf = useMemo(
    () => labelRows(marks.map((m) => ({ bucket: m.bucket, w: markLabel(m).width })), bucketPx),
    [marks, bucketPx],
  )
  const rows = Math.max(0, ...rowOf) + 1
  const marginTop = 6 + rows * MARK_ROW_H + 6
  // 窄图(手机:每桶约 26px)x 轴标签立得更陡,否则「0.1-0.3s」们横向叠在一起
  const narrow = bucketPx < 34
  if (hist.samples === 0) {
    return (
      <p className="py-10 text-center text-sm text-muted-foreground">
        质量样本不足(turn_event 时序,新会话生效)
      </p>
    )
  }
  return (
    <ResponsiveContainer width="100%" height={height + (rows - 1) * MARK_ROW_H}>
      <BarChart
        data={hist.buckets}
        margin={{ top: marginTop, right: 8, bottom: 0, left: 0 }}
        barCategoryGap="22%"
      >
        <CartesianGrid stroke="var(--border)" strokeDasharray="0" vertical={false} />
        <XAxis
          dataKey="label"
          tick={{ fontSize: 10, fill: "var(--muted-foreground)" }}
          axisLine={{ stroke: "var(--border)" }}
          tickLine={false}
          interval={0}
          angle={narrow ? -70 : -38}
          textAnchor="end"
          height={narrow ? 68 : 56}
        />
        <YAxis
          tick={{ fontSize: 10, fill: "var(--muted-foreground)" }}
          axisLine={false}
          tickLine={false}
          width={36}
          allowDecimals={false}
        />
        <Tooltip
          cursor={{ fill: "var(--muted)", opacity: 0.5 }}
          contentStyle={{
            background: "var(--card)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            fontSize: 11,
            boxShadow: "0 8px 24px rgb(0 0 0 / 0.12)",
          }}
          formatter={(value) => [
            `${Number(value ?? 0)} 轮(${((Number(value) / hist.samples) * 100).toFixed(1)}%)`,
            "轮数",
          ]}
        />
        <Bar
          dataKey="count"
          name="轮数"
          fill={color}
          radius={[4, 4, 0, 0]}
          maxBarSize={24}
          animationDuration={600}
        />
        <PlotWidthReporter onWidth={setPlotW} />
        <PercentileMarks
          marks={marks}
          buckets={hist.buckets}
          counts={hist.buckets.map((b) => b.count)}
          rows={rowOf}
        />
      </BarChart>
    </ResponsiveContainer>
  )
}
