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
import { Activity, CloudDownload, Cpu, Pencil, Plus, Trash2, X } from "lucide-react"
import { ChartsSection } from "@/pages/models/ChartsSection"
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

/** 模型页·移动版:表格改卡片纵排、操作改图标点按(active 替代 hover),
 *  触控目标≥40px、长文本 break-all、密度收紧;逻辑全在 shared。
 *  作为设置二级页嵌入时(IA 七):顶部多一行返回入口,标签受 URL 控;不传则与独立页无异。 */
export function ModelsMobile({ onChanged, breadcrumb, tab, onTabChange }: ModelsPageProps) {
  const ctl = useModelsCatalog(onChanged, tab, onTabChange)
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
      {/* 面包屑(返回入口)放在 space-y 容器外面:它与页头的间距由面包屑自己带 */}
      {breadcrumb}
      <div className="space-y-4">
        <header className="space-y-3 border-b border-border pb-3">
          <div className="flex items-center justify-between gap-2">
            <h1 className="text-lg font-semibold tracking-tight">模型</h1>
            {!ctl.formOpen && (
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="lg"
                  className="px-3"
                  aria-label="同步上游"
                  onClick={() => void ctl.syncUpstream()}
                >
                  <CloudDownload className="size-4" />
                </Button>
                <Button size="lg" onClick={() => ctl.startCreate()}>
                  <Plus className="size-4" /> 添加
                </Button>
              </div>
            )}
          </div>
          {/* tab:整条 h-10 触控条 */}
          <div className="flex items-center gap-1 text-[13px]">
            {/* 页标题已经叫「模型」,标签叫「目录」才不重复(IA 七) */}
            <button
              className={cn(
                "flex h-10 items-center rounded-lg px-3 transition-colors",
                ctl.tab === "models"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground active:bg-muted",
              )}
              onClick={() => ctl.setTab("models")}
            >
              目录
            </button>
            <button
              className={cn(
                "flex h-10 items-center rounded-lg px-3 transition-colors",
                ctl.tab === "usage"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground active:bg-muted",
              )}
              onClick={() => ctl.setTab("usage")}
            >
              用量
            </button>
          </div>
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
              <section className="rounded-lg border border-border bg-card p-3.5">
                <div className="mb-2.5 flex items-start justify-between gap-2">
                  <h2 className="min-w-0 text-sm font-medium">
                    上游模型({ctl.upstream.models.length})
                    <span className="mt-0.5 block break-all font-mono text-[10px] font-normal text-muted-foreground">
                      {ctl.upstream.base_url}
                    </span>
                  </h2>
                  <button
                    className="-mr-1 -mt-1 flex size-10 shrink-0 items-center justify-center rounded-md text-muted-foreground active:bg-muted"
                    aria-label="关闭上游面板"
                    onClick={ctl.closeUpstream}
                  >
                    <X className="size-5" />
                  </button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {ctl.upstream.models.map((u) => (
                    <span
                      key={u.id}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-sm px-2 py-1.5 font-mono text-[11px]",
                        u.in_catalog ? "bg-muted text-muted-foreground" : "border border-border",
                      )}
                    >
                      <span className="break-all">{u.id}</span>
                      {u.in_catalog ? (
                        <span className="not-italic">已入库</span>
                      ) : (
                        <button
                          className="shrink-0 text-primary"
                          onClick={() => ctl.importFromUpstream(u.id)}
                        >
                          + 入库
                        </button>
                      )}
                    </span>
                  ))}
                </div>
                <p className="mt-2.5 text-[11px] leading-relaxed text-muted-foreground">
                  入库会预填同款凭据端点;密钥不回传,需在表单里贴一次
                </p>
              </section>
            )}
            {ctl.syncMsg && !ctl.upstream && (
              <p className="break-all text-[12px] text-muted-foreground">{ctl.syncMsg}</p>
            )}

            {!ctl.data || ctl.data.models.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border px-4 py-12 text-center text-[13px] text-muted-foreground">
                还没有模型条目;添加一条兼容 OpenAI 的端点,CC 即可经网关调用
              </div>
            ) : (
              <div className="space-y-2.5">
                {ctl.data.models.map((m) => (
                  <article
                    key={m.id}
                    className={cn(
                      "rounded-lg border border-border bg-card p-3",
                      !m.enabled && "opacity-60",
                    )}
                  >
                    {/* 首行:同步状态点 + 别名 + 徽标 */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(() => {
                        const s = syncDot(m)
                        return s ? (
                          <span className="inline-block size-1.5 shrink-0 rounded-full" style={{ background: s.dot }} title={s.title} />
                        ) : null
                      })()}
                      <span className="min-w-0 flex-1 break-all text-sm font-medium">{m.alias}</span>
                      {m.is_default && <Tag tone="primary">默认</Tag>}
                      {m.is_vision && <Tag>视觉</Tag>}
                      <Tag tone={m.enabled ? "primary" : undefined}>
                        {m.enabled ? "启用" : "停用"}
                      </Tag>
                    </div>
                    <p className="mt-1.5 break-all font-mono text-[11px] text-foreground/80">
                      {m.litellm_model}
                    </p>
                    <div className="mt-1 space-y-0.5 text-[11px] text-muted-foreground">
                      <p className="break-all font-mono">{m.base_url || "—"}</p>
                      <p className="flex flex-wrap items-center gap-1.5">
                        {m.has_key
                          ? revealed?.id === m.id
                            ? <>
                                <code
                                  onClick={() => copyKey(revealed.key)}
                                  className="break-all rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground/85"
                                >
                                  {copied ? "已复制 ✓" : revealed.key}
                                </code>
                                <button aria-label="复制密钥" onClick={() => copyKey(revealed.key)} className={copied ? "text-grow-ink" : "text-muted-foreground/60 active:text-primary"}>
                                  {copied
                                    ? <CheckIcon className="size-3.5" strokeWidth={2} />
                                    : <Copy className="size-3.5" strokeWidth={1.75} />}
                                </button>
                                <button aria-label="隐藏密钥" onClick={() => setRevealed(null)} className="text-muted-foreground/60 active:text-foreground">
                                  <EyeOff className="size-3.5" strokeWidth={1.75} />
                                </button>
                              </>
                            : <>
                                密钥已配置
                                <button aria-label="查看密钥" onClick={() => reveal(m.id)} className="text-muted-foreground/60 active:text-primary">
                                  <Eye className="size-3.5" strokeWidth={1.75} />
                                </button>
                              </>
                          : "密钥未配置"}
                      </p>
                      {m.remark && <p className="break-all">{m.remark}</p>}
                    </div>
                    <ProbeBadge state={ctl.probing[m.id]} />
                    {/* 操作行:图标点按,h-10 触控目标 */}
                    <div className="mt-2.5 flex items-center gap-2 border-t border-dashed border-border pt-2.5">
                      <button
                        className="flex h-10 flex-1 items-center justify-center gap-1.5 rounded-md text-[12px] text-muted-foreground active:bg-muted"
                        onClick={() => void ctl.probe(m)}
                      >
                        <Activity className="size-4" strokeWidth={1.75} />
                        测
                      </button>
                      <button
                        className="flex h-10 flex-1 items-center justify-center gap-1.5 rounded-md text-[12px] text-muted-foreground active:bg-muted"
                        onClick={() => ctl.startEdit(m)}
                      >
                        <Pencil className="size-4" strokeWidth={1.75} />
                        编辑
                      </button>
                      <button
                        className="flex h-10 flex-1 items-center justify-center gap-1.5 rounded-md text-[12px] text-muted-foreground active:bg-muted active:text-destructive"
                        onClick={() => void ctl.remove(m)}
                      >
                        <Trash2 className="size-4" strokeWidth={1.75} />
                        删除
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </>
  )
}

/** 用量视图·移动版:统计卡 2 列、图表共用公共件(自适应宽)、会话改纵排列表。 */
function UsageView() {
  const { data, projects, total, daily, cacheRate, picked, setPicked, active,
    modelRows, vendors, pickedModel, setPickedModel, pickedLabel } = useUsageData()
  const [quality, setQuality] = useState<QualityResponse | null>(null)
  useEffect(() => {
    fetchUsageQuality().then(setQuality).catch(() => setQuality(null))
  }, [])
  const q = quality?.overall

  return (
    <div className="space-y-4">
      {/* 统计头卡:2 列紧凑 */}
      <div className="grid grid-cols-2 gap-2">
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
          sub={active ? `下钻:${active.name}` : "点条形下钻会话"}
        />

      {/* token 质量指标(P1.5):移动版 2 列紧凑 */}
      <div className="grid grid-cols-2 gap-2">
        <Stat
          label="首 token P50"
          value={q ? fmtMs(q.ttft_p50_ms) : "—"}
          sub={q ? `P95 ${fmtMs(q.ttft_p95_ms)}` : "turn_event 时序"}
        />
        <Stat label="输出吞吐 P50" value={q && q.tps_p50 != null && q.tps_p50 > 0 ? `${q.tps_p50} tok/s` : "—"} sub={q ? `${q.samples} 轮` : ""} />
        <Stat label="排队 P50" value={q ? fmtMs(q.queue_p50_ms) : "—"} sub="收到→开跑" />
        <Stat label="生成 P50" value={q ? fmtMs(q.gen_p50_ms) : "—"} sub="首token→完成" />
      </div>
      </div>

      {/* 折线:30 天趋势 */}
      <section className="rounded-lg border border-border bg-card p-3.5">
        <h3 className="mb-2 text-[13px] font-medium">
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
            height={180}
            series={[
              { key: "input_tokens", label: "输入" },
              { key: "cache_read", label: "缓存读" },
              { key: "output_tokens", label: "输出" },
              { key: "cache_creation", label: "缓存写" },
            ]}
          />
        ) : (
          <p className="py-8 text-center text-[13px] text-muted-foreground">
            记录不足两天,发起对话后可看趋势
          </p>
        )}
      </section>

            {/* 条形:模型对比(2026-12-06 细化,点选联动折线口径) */}
      {modelRows.length > 1 ? (
        <section className="rounded-lg border border-border bg-card p-4">
          <h3 className="mb-3 text-[13px] font-medium">模型对比(点击切换曲线)</h3>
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

      {/* 条形:项目对比(点选下钻) */}
      <section className="rounded-lg border border-border bg-card p-3.5">
        <h3 className="mb-2.5 text-[13px] font-medium">项目对比(点条下钻会话)</h3>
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
          <p className="py-8 text-center text-[13px] text-muted-foreground">还没有用量记录</p>
        )}
      </section>

      {/* 会话明细:选中项目的 sessions,纵排列表 */}
      <section className="rounded-lg border border-border bg-card p-3.5">
        <h3 className="mb-1 text-[13px] font-medium">
          会话明细{active ? ` · ${active.name}` : "(先在上方选项目)"}
        </h3>
        {active && (active.sessions ?? []).length > 0 ? (
          <div className="divide-y divide-border">
            {(active.sessions ?? []).map((s) => (
              <div key={s.cc_session_id} className="py-2">
                <p className="break-all text-[13px]">{s.title}</p>
                <p className="mt-0.5 flex items-baseline gap-2 text-[11px] text-muted-foreground">
                  <span
                    className="min-w-0 flex-1 break-all font-mono text-[10px]"
                    onClick={() =>
                      void navigator.clipboard?.writeText(s.cc_session_id).catch(() => {})
                    }
                  >
                    {s.cc_session_id.slice(0, 8)}…(点按复制)
                  </span>
                  <span className="shrink-0 tabular-nums">{s.requests} 次</span>
                  <span className="shrink-0 font-medium tabular-nums text-foreground">
                    {fmtTokens(s.total)}
                  </span>
                </p>
              </div>
            ))}
          </div>
        ) : (
          <p className="py-8 text-center text-[13px] text-muted-foreground">
            {active ? "该项目暂无会话记录" : "点击项目条查看其会话级消耗"}
          </p>
        )}
      </section>

      {/* 热力:天 x 小时(组件自带横向滚动) */}
      <section className="rounded-lg border border-border bg-card p-3.5">
        <h3 className="mb-2.5 text-[13px] font-medium">活跃热力(近 28 天 x 24 小时,北京时区)</h3>
        {(data?.heatmap ?? []).length > 0 ? (
          <Heatmap cells={data!.heatmap!} />
        ) : (
          <p className="py-8 text-center text-[13px] text-muted-foreground">还没有请求记录</p>
        )}
      </section>

      <p className="text-[10px] leading-relaxed text-muted-foreground">
        数据源:CC 会话转录(jsonl,含网关与直连);口径:assistant 消息 usage,同请求去重
      </p>
    </div>
  )
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card px-3 py-2.5">
      <div className="text-[10px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-lg font-semibold tabular-nums tracking-tight">{value}</div>
      {sub && <div className="mt-0.5 truncate text-[10px] text-muted-foreground/70">{sub}</div>}
    </div>
  )
}

/** 网关状态条·移动版:文案映射在 shared.gatewayInfo;纵向收紧、全文折行。 */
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
    <div className="rounded-lg border border-border bg-card px-3.5 py-2.5 text-[12px]">
      <div className="flex items-center gap-2">
        <span
          className="inline-block size-1.5 shrink-0 rounded-full"
          style={{ background: dot }}
        />
        <span
          className={cn(
            "min-w-0 flex-1 break-all",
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
            className="shrink-0 rounded-md border border-border px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
          >
            {busy ? "处理中…" : state === "running" ? "停止" : "启动"}
          </button>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={onSync}
          title="把模型目录投影进网关 DB(热生效零重启);表里没有的回落 config 种子"
          className="shrink-0 rounded-md border border-border px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        >
          {busy ? "处理中…" : "同步"}
        </button>
        <span className="flex shrink-0 items-center gap-1 text-[10px] text-muted-foreground">
          <Cpu className="size-3" strokeWidth={1.75} />
          LiteLLM
        </span>
      </div>
      {msg && (
        <p className="mt-1.5 break-all text-[10px] text-muted-foreground">{msg}</p>
      )}
    </div>
  )
}

/** 探测结果·移动版:无悬停,全文折行直出。 */
function ProbeBadge({ state }: { state: ProbeState | undefined }) {
  if (state == null) return null
  if (state === "loading") {
    return <p className="mt-1.5 text-[11px] text-muted-foreground">探测中…</p>
  }
  return (
    <p
      className={cn(
        "mt-1.5 break-all text-[11px] leading-relaxed",
        state.ok ? "text-primary" : "text-destructive",
      )}
    >
      {state.ok ? `✓ ${state.latency_ms}ms` : `✗ ${state.detail}`}
    </p>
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

/** 表单·移动版:单列纵排、输入框 h-10、提交钮整宽;提交逻辑在 shared。 */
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
  const { f, set, msg, submit, test, testState } = useModelForm(editing, preset, onDone)

  return (
    <section className="rounded-lg border border-border bg-card p-3.5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="min-w-0 flex-1 break-all text-sm font-medium">
          {editing ? `编辑 ${editing.alias}` : "添加模型"}
        </h2>
        <button
          className="-mr-1 flex size-10 shrink-0 items-center justify-center rounded-md text-muted-foreground active:bg-muted"
          aria-label="取消"
          onClick={onCancel}
        >
          <X className="size-5" />
        </button>
      </div>
      <div className="space-y-3">
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          别名(即 /模型 的名字)
          <Input
            className="h-10 text-sm"
            placeholder="如 glm"
            value={f.alias}
            disabled={editing != null}
            onChange={(e) => set("alias", e.target.value)}
          />
          {editing && <span className="block text-[11px]">别名不支持修改(删除重建)</span>}
        </label>
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          litellm_model
          <Input
            className="h-10 font-mono text-sm"
            placeholder="如 openai/glm-4.6"
            value={f.litellm_model}
            onChange={(e) => set("litellm_model", e.target.value)}
          />
        </label>
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          Base URL(可选)
          <Input
            className="h-10 font-mono text-sm"
            placeholder="如 https://open.bigmodel.cn/api/paas/v4"
            value={f.base_url}
            onChange={(e) => set("base_url", e.target.value)}
          />
        </label>
        <label className="block space-y-1.5 text-xs text-muted-foreground">
          API Key
          <Input
            className="h-10 text-sm"
            type="password"
            placeholder={editing ? "留空=保持不变" : "可选,仅存服务端"}
            value={f.api_key}
            onChange={(e) => set("api_key", e.target.value)}
          />
        </label>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px]">
        <Check label="默认模型" checked={f.is_default} onChange={(v) => set("is_default", v)} />
        <Check label="视觉模型" checked={f.is_vision} onChange={(v) => set("is_vision", v)} />
        <Check label="启用" checked={f.enabled} onChange={(v) => set("enabled", v)} />
      </div>
      <label className="mt-3 block space-y-1.5 text-xs text-muted-foreground">
        备注(可选)
        <Input
          className="h-10 text-sm"
          placeholder="如 智谱官方端点,便宜大碗"
          value={f.remark}
          onChange={(e) => set("remark", e.target.value)}
        />
      </label>
      <label className="mt-3 block space-y-1.5 text-xs text-muted-foreground">
        上下文窗口 token(可选)
        <Input
          className="h-10 text-sm tabular-nums"
          inputMode="numeric"
          placeholder="留空按模型名自动,如 1000000 = 100 万"
          value={f.context_window}
          onChange={(e) => set("context_window", e.target.value.replace(/[^0-9]/g, ""))}
        />
      </label>
      <div className="mt-4 flex gap-2">
        <Button size="lg" className="flex-1" onClick={() => void submit()}>
          {editing ? "保存" : "创建"}
        </Button>
        <Button
          size="lg"
          variant="outline"
          disabled={testState === "loading"}
          onClick={() => void test()}
        >
          {testState === "loading" ? "测试中…" : "测试"}
        </Button>
        <Button size="lg" variant="outline" onClick={onCancel}>
          取消
        </Button>
      </div>
      {msg && <p className="mt-2 break-all text-xs text-destructive">{msg}</p>}
      {testState && testState !== "loading" && (
        <p
          className={`mt-1 break-all text-xs ${testState.ok ? "text-grow-ink" : "text-destructive"}`}
        >
          {testState.ok
            ? `✓ ${testState.detail}(${testState.latency_ms}ms)`
            : `✗ ${testState.detail}`}
        </p>
      )}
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
    <label className="flex min-h-10 cursor-pointer items-center gap-2 text-foreground">
      <input
        type="checkbox"
        className="size-4 accent-[var(--primary)]"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  )
}
