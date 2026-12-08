import { useEffect, useState, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { BarList, Heatmap, LineChart } from "@/components/charts"
import { fmtCompact } from "@/lib/chartData"
import { fmtTokens, fmtMs, fetchUsageQuality, type QualityResponse } from "@/lib/usageApi"
import { fetchModelKey } from "@/lib/modelsApi"
import { Check as CheckIcon, Copy, Eye, EyeOff } from "lucide-react"
import type { ModelEntryItem, ModelsResponse } from "@/lib/modelsApi"
import { cn } from "@/lib/utils"
import { CloudDownload, Cpu, Plus, X } from "lucide-react"
import { ChartsSection } from "@/pages/models/ChartsSection"
import { ModelIdCell, ProtocolModelFields } from "@/pages/models/ProtocolFields"
import {
  gatewayInfo,
  syncDot,
  useModelsCatalog,
  useModelForm,
  useUsageData,
  type ModelCreatePreset,
  type ModelsPageProps,
  type ProbeState,
} from "./shared"

/** 模型页·桌面版:现有布局收编——目录表格(全列)+ 网关状态 + 上游面板 + 用量图表;
 *  逻辑全在 shared,此处只做渲染。
 *  作为设置二级页嵌入时(IA 七):顶部多一行面包屑,标签受 URL 控;不传则与独立页无异。 */
export function ModelsDesktop({ onChanged, breadcrumb, tab, onTabChange }: ModelsPageProps) {
  const ctl = useModelsCatalog(onChanged, tab, onTabChange)
  // 小眼睛:按需查看密钥明文(单条展开;再点收起);明文可一键复制
  const [revealed, setRevealed] = useState<{ id: number; key: string } | null>(null)
  const [copied, setCopied] = useState(false)
  const reveal = (id: number) => {
    if (revealed?.id === id) return setRevealed(null)
    setCopied(false)
    fetchModelKey(id)
      .then((k: string) => setRevealed(k ? { id, key: k } : null))
      .catch(() => setRevealed(null))
  }
  const copyKey = (k: string) => {
    navigator.clipboard
      ?.writeText(k)
      .then(() => {
        setCopied(true)
        setTimeout(() => setCopied(false), 1500)
      })
      .catch(() => {})
  }

  return (
    <>
      {/* 面包屑放在 space-y 容器外面:它与页头的间距由面包屑自己带,不被 24px 的纵向节奏撑开 */}
      {breadcrumb}
      <div className="space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
          <div className="flex items-center gap-4">
            <h1 className="text-xl font-semibold tracking-tight">模型</h1>
            <div className="flex items-center gap-1 text-[13px]">
              {/* 页标题已经叫「模型」,标签叫「目录」才不重复(IA 七) */}
              <button
                className={cn(
                  "rounded-lg px-2.5 py-1 transition-colors",
                  ctl.tab === "models"
                    ? "bg-primary/10 font-medium text-primary"
                    : "text-muted-foreground hover:text-foreground",
                )}
                onClick={() => ctl.setTab("models")}
              >
                目录
              </button>
              <button
                className={cn(
                  "rounded-lg px-2.5 py-1 transition-colors",
                  ctl.tab === "usage"
                    ? "bg-primary/10 font-medium text-primary"
                    : "text-muted-foreground hover:text-foreground",
                )}
                onClick={() => ctl.setTab("usage")}
              >
                用量
              </button>
            </div>
          </div>
          {!ctl.formOpen && (
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" onClick={() => void ctl.syncUpstream()}>
                <CloudDownload className="size-3.5" /> 同步上游
              </Button>
              <Button variant="outline" size="sm" onClick={() => ctl.startCreate()}>
                <Plus className="size-3.5" /> 添加模型
              </Button>
            </div>
          )}
        </header>

        {ctl.tab === "usage" ? (
          <UsageView />
        ) : (
          <>
            <GatewayBar gateway={ctl.data?.gateway} hasEnabled={ctl.hasEnabled}
                        busy={ctl.gwBusy} msg={ctl.gwMsg} onPower={ctl.gwPower}
                        onSync={ctl.gwSyncNow} />

            {ctl.formOpen && (
              <ModelForm
                key={ctl.editing?.id ?? ctl.creating?.alias ?? "new"}
                editing={ctl.editing}
                preset={ctl.creating ?? undefined}
                onDone={() => {
                  ctl.closeForm()
                  ctl.reload()
                  onChanged?.()
                }}
                onCancel={ctl.closeForm}
              />
            )}

            {ctl.upstream && !ctl.formOpen && (
              <section className="rounded-lg border border-border bg-card p-4">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="text-sm font-medium">
                    上游模型({ctl.upstream.models.length})
                    <span className="ml-2 font-mono text-[11px] font-normal text-muted-foreground">
                      {ctl.upstream.base_url}
                    </span>
                  </h2>
                  <button
                    className="text-muted-foreground transition-colors hover:text-foreground"
                    onClick={ctl.closeUpstream}
                  >
                    <X className="size-4" />
                  </button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {ctl.upstream.models.map((u) => (
                    <span
                      key={u.id}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-sm px-2 py-1 font-mono text-[11px]",
                        u.in_catalog ? "bg-muted text-muted-foreground" : "border border-border",
                      )}
                    >
                      {u.id}
                      {u.in_catalog ? (
                        <span className="not-italic">已入库</span>
                      ) : (
                        <button
                          className="text-primary transition-colors hover:underline"
                          onClick={() => ctl.importFromUpstream(u.id)}
                        >
                          + 入库
                        </button>
                      )}
                    </span>
                  ))}
                </div>
                <p className="mt-3 text-[11px] text-muted-foreground">
                  入库会预填同款凭据端点;密钥不回传,需在表单里贴一次
                </p>
              </section>
            )}
            {ctl.syncMsg && !ctl.upstream && (
              <p className="text-[13px] text-muted-foreground">{ctl.syncMsg}</p>
            )}

            {!ctl.data || ctl.data.models.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
                还没有模型条目;添加一条兼容 OpenAI 的端点,CC 即可经网关调用
              </div>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-border bg-card">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-border text-[11px] text-muted-foreground">
                      <th className="px-3 py-2.5 font-medium">别名</th>
                      <th className="px-3 py-2.5 font-medium" title="协议 + 模型 ID 拼成的整串,即真正写进网关的模型名">协议 / 模型</th>
                      <th className="w-44 px-3 py-2.5 font-medium">Base URL</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">密钥</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">状态</th>
                      <th className="px-3 py-2.5 font-medium">备注</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {ctl.data.models.map((m) => (
                      <tr
                        key={m.id}
                        className={cn("transition-colors hover:bg-muted/50", !m.enabled && "opacity-60")}
                      >
                        <td className="whitespace-nowrap px-3 py-2.5">
                          {/* nowrap:别名列曾允许折行,同步圆点/「默认」标签各自掉行、长别名
                              在连字符处断开,把整行撑高(deepseek-v4-pro 实见) */}
                          <div className="flex items-center gap-1.5">
                            {(() => {
                              const s = syncDot(m)
                              return s ? (
                                <span className="inline-block size-1.5 shrink-0 rounded-full" style={{ background: s.dot }} title={s.title} />
                              ) : null
                            })()}
                            <span className="font-medium">{m.alias}</span>
                            {m.is_default && <Tag tone="primary">默认</Tag>}
                            {m.is_vision && <Tag>视觉</Tag>}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-[11px]"><ModelIdCell litellmModel={m.litellm_model} /></td>
                        <td className="max-w-44 truncate px-3 py-2.5 font-mono text-[11px] text-muted-foreground" title={m.base_url}>
                          {m.base_url || "—"}
                        </td>
                        <td className="px-3 py-2.5 text-[12px]">
                          {m.has_key ? (
                            revealed?.id === m.id ? (
                              <span className="flex items-center gap-1.5">
                                <code
                                  title="点击复制"
                                  onClick={() => copyKey(revealed.key)}
                                  className="max-w-40 cursor-copy truncate rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-foreground/85"
                                >
                                  {revealed.key}
                                </code>
                                <button
                                  title="复制密钥"
                                  aria-label="复制密钥"
                                  onClick={() => copyKey(revealed.key)}
                                  className={
                                    "shrink-0 transition-colors " +
                                    (copied
                                      ? "text-grow-ink"
                                      : "text-muted-foreground/60 hover:text-primary")
                                  }
                                >
                                  {copied
                                    ? <CheckIcon className="size-3.5" strokeWidth={2} />
                                    : <Copy className="size-3.5" strokeWidth={1.75} />}
                                </button>
                                <button
                                  title="隐藏密钥"
                                  onClick={() => setRevealed(null)}
                                  className="text-muted-foreground/60 transition-colors hover:text-foreground"
                                >
                                  <EyeOff className="size-3.5" strokeWidth={1.75} />
                                </button>
                              </span>
                            ) : (
                              <span className="flex items-center gap-1.5 whitespace-nowrap">
                                已配置
                                <button
                                  title="查看密钥"
                                  onClick={() => reveal(m.id)}
                                  className="text-muted-foreground/60 transition-colors hover:text-primary"
                                >
                                  <Eye className="size-3.5" strokeWidth={1.75} />
                                </button>
                              </span>
                            )
                          ) : (
                            <span className="whitespace-nowrap text-muted-foreground">未配置</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5">
                          <Tag tone={m.enabled ? "primary" : undefined}>
                            {m.enabled ? "启用" : "停用"}
                          </Tag>
                          <ProbeBadge state={ctl.probing[m.id]} />
                        </td>
                        <td className="w-36 max-w-36 truncate px-3 py-2.5 text-[12px] text-muted-foreground" title={m.remark}>
                          {m.remark || "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right whitespace-nowrap">
                          <button
                            className="text-[12px] text-muted-foreground transition-colors hover:text-primary"
                            onClick={() => void ctl.probe(m)}
                          >
                            测
                          </button>
                          <button
                            className="ml-3 text-[12px] text-muted-foreground transition-colors hover:text-primary"
                            onClick={() => ctl.startEdit(m)}
                          >
                            编辑
                          </button>
                          <button
                            className="ml-3 text-[12px] text-muted-foreground transition-colors hover:text-destructive"
                            onClick={() => void ctl.remove(m)}
                          >
                            <X className="mr-0.5 inline size-3" />
                            删除
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </>
  )
}

/** 用量视图:统计头卡 + 30 天折线 + 项目条形(点选下钻会话)+ 天x小时热力。 */
function UsageView() {
  const { data, projects, total, daily, cacheRate, picked, setPicked, active,
    modelRows, vendors, pickedModel, setPickedModel, pickedLabel } = useUsageData()
  const [quality, setQuality] = useState<QualityResponse | null>(null)
  useEffect(() => {
    fetchUsageQuality().then(setQuality).catch(() => setQuality(null))
  }, [])
  const q = quality?.overall

  return (
    <div className="space-y-6">
      {/* 统计头卡 */}
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Stat label="总消耗" value={total ? fmtTokens(total.total) : "—"} sub="tokens 全口径" />
        <Stat
          label="请求次数"
          value={total ? total.requests.toLocaleString() : "—"}
          sub={total ? Object.keys(total.models).length + " 个模型" : ""}
        />
        <Stat label="缓存命中率" value={cacheRate ? `${cacheRate}%` : "—"} sub="缓存读占总消耗" />
        <Stat
          label="项目数"
          value={String(projects.length)}
          sub={active ? `下钻:${active.name}` : "点条形图下钻会话"}
        />
      </div>

      {/* token 质量指标(P1.5):首token/排队/吞吐——turn_event 时序口径 */}
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Stat
          label="首 token 延迟 P50"
          value={q ? fmtMs(q.ttft_p50_ms) : "—"}
          sub={q ? `P95 ${fmtMs(q.ttft_p95_ms)} · ${q.samples} 轮` : "turn_event 时序"}
        />
        <Stat
          label="输出吞吐 P50"
          value={q && q.tps_p50 != null && q.tps_p50 > 0 ? `${q.tps_p50} tok/s` : "—"}
          sub={q ? `输出中位 ${q.output_p50 != null ? fmtTokens(q.output_p50) : "—"} tokens` : "输出tokens/生成时长"}
        />
        <Stat
          label="排队时长 P50"
          value={q ? fmtMs(q.queue_p50_ms) : "—"}
          sub="消息收到→开始执行"
        />
        <Stat
          label="纯生成时长 P50"
          value={q ? fmtMs(q.gen_p50_ms) : "—"}
          sub={quality && Object.keys(quality.models).length > 1
            ? Object.entries(quality.models).map(([m, v]) => `${m.split("/").pop()} ${fmtMs(v.ttft_p50_ms)}`).join(" · ")
            : "首token→回复完成"}
        />
      </div>

      {/* 折线:30 天趋势 */}
      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-2 text-sm font-medium">
          每日消耗四维(近 30 天,北京时区)· {pickedLabel}
        </h3>
            {/* 模型/供应商筛选(2026-12-06 细化):点选切换折线口径 */}
            <div className="mb-3 flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-muted-foreground">口径:</span>
              {(() => {
                const chip = (val: string, label: string) => (
                  <button
                    key={val}
                    type="button"
                    onClick={() => setPickedModel((prev) => (prev === val ? "" : val))}
                    className={cn(
                      "rounded-md border px-2 py-0.5 text-[11px] transition-colors",
                      pickedModel === val
                        ? "border-primary bg-primary/10 text-primary"
                        : "border-border text-muted-foreground hover:border-primary hover:text-primary",
                    )}
                  >
                    {label}
                  </button>
                )
                return [
                  chip("", "全部(聚合)"),
                  ...vendors.map((v) => chip(`vendor:${v.name}`, `${v.name} ${fmtCompact(v.total)}`)),
                  ...modelRows.map((m) => chip(`model:${m.name}`, m.name)),
                ]
              })()}
            </div>
        {daily.length > 1 ? (
          <LineChart
            points={daily}
            series={[
              { key: "input_tokens", label: "输入" },
              { key: "cache_read", label: "缓存读" },
              { key: "output_tokens", label: "输出" },
              { key: "cache_creation", label: "缓存写" },
            ]}
          />
        ) : (
          <p className="py-10 text-center text-sm text-muted-foreground">
            记录不足两天,发起对话后可看趋势
          </p>
        )}
      </section>

      {/* 折线:首 token 延迟日趋势(质量口径,秒) */}
      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-2 text-sm font-medium">首 token 延迟 P50 趋势(近 30 天,秒)</h3>
        {quality && quality.daily.length > 1 ? (
          <LineChart
            points={quality.daily.map((d) => ({ date: d.date, ttft_s: +(d.ttft_p50_ms / 1000).toFixed(1) }))}
            series={[{ key: "ttft_s", label: "首token P50(秒)" }]}
          />
        ) : (
          <p className="py-10 text-center text-sm text-muted-foreground">
            质量样本不足(turn_event 时序,新会话生效)
          </p>
        )}
      </section>

      {/* 条形:模型对比(2026-12-06 细化,点选联动折线口径) */}
      {modelRows.length > 1 ? (
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-medium">模型对比(点击切换上方曲线)</h3>
          <BarList
            items={modelRows.map((m) => ({
              key: m.name,
              label: `${m.vendor ? m.vendor + " · " : ""}${m.name}`,
              value: m.total,
            }))}
            activeKey={pickedModel.startsWith("model:") ? pickedModel.slice(6) : undefined}
            onPick={(k) => setPickedModel((prev) =>
              prev === `model:${k}` ? "" : `model:${k}`)}
          />
        </section>
      ) : null}

      {/* 图表分析(2026-12-06 丰富化):分位对比表 + 直方图 + 构成图 */}
      <ChartsSection quality={quality} modelOrder={modelRows.map((m) => m.name)} />

      <div className="grid gap-6 xl:grid-cols-2">
        {/* 条形:项目对比(点选下钻) */}
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-medium">项目对比(点击下钻会话)</h3>
          {projects.length > 0 ? (
            <BarList
              items={projects.map((p) => ({
                key: p.project_key,
                label: p.project_id == null ? `${p.name}(已删)` : p.name,
                value: p.total,
              }))}
              activeKey={picked ?? undefined}
              onPick={(k) => setPicked((prev) => (prev === k ? null : k))}
            />
          ) : (
            <p className="py-10 text-center text-sm text-muted-foreground">还没有用量记录</p>
          )}
        </section>

        {/* 会话明细:选中项目的 sessions */}
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-sm font-medium">
            会话明细{active ? ` · ${active.name}` : "(先在左边选项目)"}
          </h3>
          {active && (active.sessions ?? []).length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-border text-[11px] text-muted-foreground">
                    <th className="py-2 pr-3 font-medium">会话</th>
                    <th className="py-2 pr-3 font-medium">请求</th>
                    <th className="py-2 font-medium">消耗</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {(active.sessions ?? []).map((s) => (
                    <tr key={s.cc_session_id}>
                      <td className="max-w-52 truncate py-2 pr-3">
                        {s.title}
                        <span
                          className="ml-1.5 cursor-copy font-mono text-[10px] text-muted-foreground"
                          title={`${s.cc_session_id}(双击复制)`}
                          onDoubleClick={() =>
                            void navigator.clipboard?.writeText(s.cc_session_id).catch(() => {})
                          }
                        >
                          {s.cc_session_id.slice(0, 8)}…
                        </span>
                      </td>
                      <td className="py-2 pr-3 tabular-nums text-muted-foreground">{s.requests}</td>
                      <td className="py-2 tabular-nums font-medium">{fmtTokens(s.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="py-10 text-center text-sm text-muted-foreground">
              {active ? "该项目暂无会话记录" : "点击左侧项目条查看其会话级消耗"}
            </p>
          )}
        </section>
      </div>

      {/* 热力:天 x 小时 */}
      <section className="rounded-lg border border-border bg-card p-4">
        <h3 className="mb-3 text-sm font-medium">活跃热力(近 28 天 x 24 小时,北京时区)</h3>
        {(data?.heatmap ?? []).length > 0 ? (
          <Heatmap cells={data!.heatmap!} />
        ) : (
          <p className="py-10 text-center text-sm text-muted-foreground">还没有请求记录</p>
        )}
      </section>

      <p className="text-[11px] text-muted-foreground">
        数据源:CC 会话转录(jsonl,含网关与直连);口径:assistant 消息 usage,同请求去重
      </p>
    </div>
  )
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card px-4 py-3">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-xl font-semibold tabular-nums tracking-tight">{value}</div>
      {sub && <div className="mt-0.5 text-[10px] text-muted-foreground/70">{sub}</div>}
    </div>
  )
}

/** 网关状态条:配色与文案映射在 shared.gatewayInfo,此处只渲染。 */
function GatewayBar({
  gateway,
  hasEnabled,
  busy,
  msg,
  onPower,
  onSync,
}: {
  gateway: ModelsResponse["gateway"] | undefined
  hasEnabled: boolean
  busy: boolean
  msg: string
  onPower: (on: boolean) => void
  onSync: () => void
}) {
  const { state, dot, text } = gatewayInfo(gateway)
  const canStart = state === "off" ? hasEnabled : state === "failed"
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border bg-card px-4 py-2.5 text-[13px]">
      <span
        className="inline-block size-1.5 shrink-0 rounded-full"
        style={{ background: dot }}
      />
      <span
        className={cn(
          state === "failed" && "text-destructive",
          state === "running" && "text-primary",
          state === "off" && "text-muted-foreground",
        )}
      >
        {text}
      </span>
      {(canStart || state === "running") && (
        <button
          type="button"
          disabled={busy || state === "starting"}
          onClick={() => onPower(state !== "running")}
          className="rounded-md border border-border px-2 py-0.5 text-[12px] text-muted-foreground transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        >
          {busy ? "处理中…" : state === "running" ? "停止" : "启动"}
        </button>
      )}
      <button
        type="button"
        disabled={busy}
        onClick={onSync}
        title="把模型目录投影进网关 DB(热生效零重启);表里没有的回落 config 种子"
        className="rounded-md border border-border px-2 py-0.5 text-[12px] text-muted-foreground transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
      >
        {busy ? "处理中…" : "同步"}
      </button>
      <span className="ml-auto flex items-center gap-1 text-[11px] text-muted-foreground">
        <Cpu className="size-3" strokeWidth={1.75} />
        LiteLLM 网关
      </span>
      {msg && (
        <span className="w-full text-[11px] text-muted-foreground">{msg}</span>
      )}
    </div>
  )
}

/** 探测结果徽标:加载中灰字 / 通=绿✓延迟 / 不通=红✗摘要(悬停看全文)。 */
function ProbeBadge({ state }: { state: ProbeState | undefined }) {
  if (state == null) return null
  if (state === "loading") {
    return <span className="block text-[11px] text-muted-foreground">探测中…</span>
  }
  return (
    <span
      className={cn(
        "block max-w-56 truncate text-[11px]",
        state.ok ? "text-primary" : "text-destructive",
      )}
      title={state.detail}
    >
      {state.ok ? `✓ ${state.latency_ms}ms` : `✗ ${state.detail}`}
    </span>
  )
}

/** 小 tag:默认/视觉/启用状态徽标;tone=primary 时松绿实底,否则纸灰。 */
function Tag({ children, tone }: { children: ReactNode; tone?: "primary" }) {
  return (
    <span
      className={cn(
        "rounded-sm px-1.5 py-px text-[10px]",
        tone === "primary" ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground",
      )}
    >
      {children}
    </span>
  )
}

/** 新增/编辑表单:编辑态 alias 禁用(PATCH 不支持改名),api_key 留空=保持不变。 */
function ModelForm({
  editing,
  preset,
  onDone,
  onCancel,
}: {
  editing: ModelEntryItem | null
  preset?: ModelCreatePreset
  onDone: () => void
  onCancel: () => void
}) {
  const { f, set, patch, msg, submit, test, testState } = useModelForm(editing, preset, onDone)

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-medium">{editing ? `编辑 ${editing.alias}` : "添加模型"}</h2>
        <button
          className="text-muted-foreground transition-colors hover:text-foreground"
          onClick={onCancel}
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <label className="space-y-1 text-xs text-muted-foreground">
          别名(即 /模型 的名字)
          <Input
            className="h-8 text-xs"
            placeholder="如 glm"
            value={f.alias}
            disabled={editing != null}
            onChange={(e) => set("alias", e.target.value)}
          />
          {editing && <span className="block text-[11px]">别名不支持修改(删除重建)</span>}
        </label>
        <ProtocolModelFields
          protocol={f.protocol}
          modelId={f.model_id}
          onChange={patch}
        />
        <label className="space-y-1 text-xs text-muted-foreground">
          Base URL(可选)
          <Input
            className="h-8 font-mono text-xs"
            placeholder="如 https://open.bigmodel.cn/api/paas/v4"
            value={f.base_url}
            onChange={(e) => set("base_url", e.target.value)}
          />
        </label>
        <label className="space-y-1 text-xs text-muted-foreground">
          API Key
          <Input
            className="h-8 text-xs"
            type="password"
            placeholder={editing ? "留空=保持不变" : "可选,仅存服务端"}
            value={f.api_key}
            onChange={(e) => set("api_key", e.target.value)}
          />
        </label>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs">
        <Check label="默认模型" checked={f.is_default} onChange={(v) => set("is_default", v)} />
        <Check label="视觉模型" checked={f.is_vision} onChange={(v) => set("is_vision", v)} />
        <Check label="启用" checked={f.enabled} onChange={(v) => set("enabled", v)} />
      </div>
      <label className="mt-3 block space-y-1 text-xs text-muted-foreground">
        备注(可选)
        <Input
          className="h-8 text-xs"
          placeholder="如 智谱官方端点,便宜大碗"
          value={f.remark}
          onChange={(e) => set("remark", e.target.value)}
        />
      </label>
      <label className="mt-3 block space-y-1 text-xs text-muted-foreground">
        上下文窗口 token(可选)
        <Input
          className="h-8 text-xs tabular-nums"
          inputMode="numeric"
          placeholder="留空按模型名自动,如 1000000 = 100 万"
          value={f.context_window}
          onChange={(e) => set("context_window", e.target.value.replace(/[^0-9]/g, ""))}
        />
      </label>
      <div className="mt-4 flex items-center gap-2">
        <Button size="sm" className="h-8" onClick={() => void submit()}>
          {editing ? "保存" : "创建"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-8"
          disabled={testState === "loading"}
          onClick={() => void test()}
        >
          {testState === "loading" ? "测试中…" : "测试"}
        </Button>
        <Button size="sm" variant="outline" className="h-8" onClick={onCancel}>
          取消
        </Button>
        {msg && <span className="text-xs text-destructive">{msg}</span>}
        {testState && testState !== "loading" && (
          <span className={`text-xs ${testState.ok ? "text-grow-ink" : "text-destructive"}`}>
            {testState.ok ? `✓ ${testState.detail}(${testState.latency_ms}ms)` : `✗ ${testState.detail}`}
          </span>
        )}
      </div>
    </section>
  )
}

function Check({
  label,
  checked,
  onChange,
}: {
  label: string
  checked: boolean
  onChange: (v: boolean) => void
}) {
  return (
    <label className="flex cursor-pointer items-center gap-1.5 text-foreground">
      <input
        type="checkbox"
        className="size-3.5 accent-[var(--primary)]"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  )
}
