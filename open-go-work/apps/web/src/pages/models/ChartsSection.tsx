/** 图表分析区(2026-12-06 用量页丰富化):分位对比表 + 时序直方图 + 构成图。
 * Desktop/Mobile 共用这一份实现(只分皮的部分——卡片内边距/字号——由 density 控制),
 * 禁止两版各写一套。数据全部来自 GET /api/usage/quality(服务端已聚合),
 * 本组件只做:模型筛选(直方图口径)+ 塑形(lib/chartData,已单测)+ 渲染。 */
import { useMemo, useState } from "react"
import { Donut, HistChart, SegBar, SERIES } from "@/components/charts"
import { fmtDur } from "@/lib/chartData"
import type { LatencyHistogram, QualityResponse } from "@/lib/usageApi"

/** 一行分位对比:名字 + P50/P95/P99/均值 + 样本数。
 *  均值与 P50 并排是刻意的:均值 ≫ P50 = 有长尾拖累(偏态一眼可见)。 */
function QuantileRow({
  name,
  tag,
  values,
  highlight,
}: {
  name: string
  tag?: string
  /** [P50, P95, P99, 均值, 样本数];null/undefined = 无有效样本,显示「—」 */
  values: [
    number | null | undefined, number | null | undefined,
    number | null | undefined, number | null | undefined, number,
  ]
  highlight?: boolean
}) {
  const cell = (v: number | null | undefined) => (
    <td className="whitespace-nowrap px-1.5 py-1.5 text-right tabular-nums">
      {v != null && v > 0 ? fmtDur(v) : "—"}
    </td>
  )
  return (
    <tr className={highlight ? "bg-primary/5" : ""}>
      <td className="pr-3 py-1.5">
        <div className="flex items-center gap-1.5">
          {tag && (
            <span className="inline-block size-2 shrink-0 rounded-sm" style={{ background: tag }} />
          )}
          <span className={"whitespace-nowrap " + (highlight ? "font-medium text-primary" : "text-foreground/90")}>
            {name}
          </span>
        </div>
      </td>
      {cell(values[0])}
      {cell(values[1])}
      {cell(values[2])}
      {cell(values[3])}
      <td className="whitespace-nowrap pl-1.5 pr-2 py-1.5 text-right tabular-nums text-muted-foreground">{values[4]}</td>
    </tr>
  )
}

/** 分位对比表:首 token / 排队 / 纯生成 三个指标 × 整体+逐模型。
 *  这块是「数字表」而非图——分位数比大小,表格比任何图都准(规范:表格也是图)。 */
function QuantileTable({
  title,
  unit,
  rows,
}: {
  title: string
  /** 取各分位的字段前缀:ttft / queue / gen */
  unit: "ttft" | "queue" | "gen"
  rows: { name: string; stat: QualityResponse["overall"]; color?: string }[]
}) {
  const pick = (s: QualityResponse["overall"], k: string) =>
    (s as unknown as Record<string, number | null | undefined>)[`${unit}_${k}`]
  return (
    <div>
      <h4 className="mb-1.5 text-[12px] font-medium text-foreground/90">{title}</h4>
      <div className="overflow-x-auto">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="text-[10px] text-muted-foreground">
              <th className="whitespace-nowrap pr-3 py-1 text-left font-normal">模型</th>
              <th className="whitespace-nowrap px-1.5 py-1 text-right font-normal">P50</th>
              <th className="whitespace-nowrap px-1.5 py-1 text-right font-normal">P95</th>
              <th className="whitespace-nowrap px-1.5 py-1 text-right font-normal">P99</th>
              <th className="whitespace-nowrap px-1.5 py-1 text-right font-normal">均值</th>
              <th className="whitespace-nowrap pl-1.5 pr-2 py-1 text-right font-normal">轮</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <QuantileRow
                key={r.name}
                name={r.name}
                tag={r.color}
                values={[
                  pick(r.stat, "p50_ms"),
                  pick(r.stat, "p95_ms"),
                  pick(r.stat, "p99_ms"),
                  pick(r.stat, "avg_ms"),
                  r.stat.samples,
                ]}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/** 图表分析区主体。compact=移动端(更紧的间距、更矮的图)。 */
export function ChartsSection({
  quality,
  modelOrder,
}: {
  quality: QualityResponse | null
  /** 模型全量登记序(配色稳定性的依据):按用量降序的模型名 */
  modelOrder: string[]
}) {
  const [histModel, setHistModel] = useState("")
  const modelNames = useMemo(
    () => Object.keys(quality?.models ?? {}).sort(),
    [quality],
  )
  const bd = quality?.breakdown
  // 逐模型色:沿用模型登记序,和上方「模型对比」条形、口径 chips 同色
  const colorOf = (name: string) => SERIES[Math.max(0, modelOrder.indexOf(name)) % SERIES.length]

  if (!quality) return null
  const o = quality.overall
  const hist = (kind: "ttft" | "gen"): LatencyHistogram | undefined => {
    if (!histModel) return kind === "ttft" ? quality.hist_ttft : quality.hist_gen
    return (kind === "ttft" ? quality.hist_ttft_by_model : quality.hist_gen_by_model)?.[histModel]
  }
  const statRows = () => [
    { name: "整体", stat: o },
    ...modelNames.map((m) => ({ name: m, stat: quality.models[m], color: colorOf(m) })),
  ]
  const ttft = hist("ttft")
  const gen = hist("gen")

  return (
    <div className="space-y-6">
      {/* 一、分位对比表:三个指标并排(窄屏堆叠) */}
      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-3 text-sm font-medium">延迟分位对比(近 30 天)</h3>
        <div className="grid gap-x-10 gap-y-5 lg:grid-cols-2 2xl:grid-cols-3">
          <QuantileTable title="首 token 延迟" unit="ttft" rows={statRows()} />
          <QuantileTable title="排队时长(消息收到 → 开始执行)" unit="queue" rows={statRows()} />
          <QuantileTable title="纯生成时长(首 token → 回复完成)" unit="gen" rows={statRows()} />
        </div>
        <p className="mt-2 text-[10px] text-muted-foreground/70">
          均值远大于 P50 = 有长尾(少数极慢的轮次把平均值拉高);看典型体验看 P50,看最差情况看 P99
        </p>
      </section>

      {/* 二、时序直方图:整体/单模型切换,带 P50/P95/P99 参考线 */}
      <section className="rounded-lg border border-border bg-card p-4">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-medium">时延分布直方图</h3>
          <div className="flex flex-wrap items-center gap-1.5">
            {[{ name: "", label: "整体" }, ...modelNames.map((m) => ({ name: m, label: m }))].map(
              ({ name, label }) => (
                <button
                  key={name}
                  type="button"
                  onClick={() => setHistModel(name)}
                  className={
                    "rounded-md border px-2 py-0.5 text-[11px] transition-colors " +
                    (histModel === name
                      ? "border-primary bg-primary/10 text-primary"
                      : "border-border text-muted-foreground hover:border-primary hover:text-primary")
                  }
                >
                  {label}
                </button>
              ),
            )}
          </div>
        </div>
        <div className="grid gap-6 xl:grid-cols-2">
          <div>
            <h4 className="mb-1 text-[12px] text-foreground/90">
              首 token 延迟{ttft ? ` · ${ttft.samples} 轮` : ""}
            </h4>
            {ttft ? (
              <HistChart hist={ttft} color={histModel ? colorOf(histModel) : SERIES[0]} />
            ) : (
              <p className="py-10 text-center text-sm text-muted-foreground">该模型暂无样本</p>
            )}
          </div>
          <div>
            <h4 className="mb-1 text-[12px] text-foreground/90">
              纯生成时长{gen ? ` · ${gen.samples} 轮` : ""}
            </h4>
            {gen ? (
              <HistChart hist={gen} color={histModel ? colorOf(histModel) : SERIES[1]} />
            ) : (
              <p className="py-10 text-center text-sm text-muted-foreground">该模型暂无样本</p>
            )}
          </div>
        </div>
        <p className="mt-2 text-[10px] text-muted-foreground/70">
          横轴为对数分档(每档约 3 倍宽);柱高 = 落在该档的轮数。参考线标在分位值所在档的柱顶
        </p>
      </section>

      {/* 三、用量构成:按模型(环图)· 按供应商(环图/独占)· token 类型(细条) */}
      {bd && (
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-medium">用量构成</h3>
          <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
            <div>
              <h4 className="mb-1 text-[12px] text-foreground/90">按模型</h4>
              <Donut slices={bd.by_model} order={modelOrder} centerLabel="按模型" />
            </div>
            <div>
              <h4 className="mb-1 text-[12px] text-foreground/90">按供应商</h4>
              <Donut
                slices={bd.by_vendor}
                order={[...bd.by_vendor.map((s) => s.name)].sort()}
                centerLabel="按供应商"
              />
            </div>
            <div className="md:col-span-2 xl:col-span-1">
              <h4 className="mb-2 text-[12px] text-foreground/90">按 token 类型</h4>
              <SegBar parts={bd.by_dim} />
              <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">
                缓存读占比高是好事:命中的上下文不用重新计算,便宜且快。
                <br />
                四维里大片独占时用比例条而非饼图——两三片的饼图读不出信息
              </p>
            </div>
          </div>
        </section>
      )}
    </div>
  )
}
