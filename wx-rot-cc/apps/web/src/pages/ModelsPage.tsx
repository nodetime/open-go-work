import { useCallback, useEffect, useState, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  createModel,
  deleteModel,
  fetchModels,
  fetchUpstream,
  probeModel,
  updateModel,
  type ModelEntryItem,
  type ModelPatchBody,
  type ModelsResponse,
  type ProbeResult,
  type UpstreamResponse,
} from "@/lib/modelsApi"
import { fetchUsage, fmtTokens, type UsageResponse } from "@/lib/usageApi"
import { cn } from "@/lib/utils"
import { CloudDownload, Cpu, Plus, X } from "lucide-react"

/** 模型:LiteLLM 网关目录管理 + 用量 tab(各项目 token 消耗,数据源 CC jsonl)。 */
export function ModelsPage({ onChanged }: { onChanged?: () => void }) {
  const [tab, setTab] = useState<"models" | "usage">("models")
  const [data, setData] = useState<ModelsResponse | null>(null)
  const [editing, setEditing] = useState<ModelEntryItem | null>(null)
  const [creating, setCreating] = useState<ModelCreatePreset | null>(null)
  const [probing, setProbing] = useState<Record<number, "loading" | ProbeResult>>({})
  const [upstream, setUpstream] = useState<UpstreamResponse | null>(null)
  const [syncMsg, setSyncMsg] = useState("")

  const load = useCallback(() => {
    fetchModels().then(setData).catch(() => {})
  }, [])

  useEffect(load, [load])

  const formOpen = creating != null || editing != null
  const closeForm = () => {
    setCreating(null)
    setEditing(null)
  }

  async function remove(m: ModelEntryItem) {
    if (!confirm(`删除模型「${m.alias}」?密钥随行删除,不可恢复。`)) return
    try {
      await deleteModel(m.id)
      if (editing?.id === m.id) closeForm()
      load()
      onChanged?.()
    } catch {
      /* 401 由全局轮询兜底 */
    }
  }

  async function probe(m: ModelEntryItem) {
    setProbing((p) => ({ ...p, [m.id]: "loading" }))
    try {
      const r = await probeModel(m.id)
      setProbing((p) => ({ ...p, [m.id]: r }))
    } catch (e) {
      setProbing((p) => ({
        ...p,
        [m.id]: { ok: false, latency_ms: 0, detail: e instanceof Error ? e.message : "探测失败" },
      }))
    }
  }

  async function syncUpstream() {
    setSyncMsg("同步中…")
    setUpstream(null)
    try {
      setUpstream(await fetchUpstream())
      setSyncMsg("")
    } catch (e) {
      setSyncMsg(e instanceof Error ? e.message : "同步失败")
    }
  }

  /** 从上游面板一键入库:预填表单(密钥不回传,需手贴一次)。 */
  function importFromUpstream(id: string) {
    setUpstream(null)
    setEditing(null)
    setCreating({
      alias: id,
      litellm_model: `anthropic/${id}`,
      base_url: upstream?.base_url ?? "",
      remark: "自上游同步",
    })
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
        <div className="flex items-center gap-4">
          <h1 className="text-xl font-semibold tracking-tight">模型</h1>
          <div className="flex items-center gap-1 text-[13px]">
            <button
              className={cn(
                "rounded-md px-2.5 py-1 transition-colors",
                tab === "models"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground hover:text-foreground"
              )}
              onClick={() => setTab("models")}
            >
              模型
            </button>
            <button
              className={cn(
                "rounded-md px-2.5 py-1 transition-colors",
                tab === "usage"
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-muted-foreground hover:text-foreground"
              )}
              onClick={() => setTab("usage")}
            >
              用量
            </button>
          </div>
        </div>
        {!formOpen && (
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => void syncUpstream()}>
              <CloudDownload className="size-3.5" /> 同步上游
            </Button>
            <Button variant="outline" size="sm" onClick={() => setCreating({})}>
              <Plus className="size-3.5" /> 添加模型
            </Button>
          </div>
        )}
      </header>

      {tab === "usage" ? (
        <UsageView />
      ) : (
        <>
      <GatewayBar gateway={data?.gateway} hasEnabled={data?.models.some((m) => m.enabled) ?? false} />

      {formOpen && (
        <ModelForm
          key={editing?.id ?? creating?.alias ?? "new"}
          editing={editing}
          preset={creating ?? undefined}
          onDone={() => {
            closeForm()
            load()
            onChanged?.()
          }}
          onCancel={closeForm}
        />
      )}

      {upstream && !formOpen && (
        <section className="rounded-md border border-border bg-card p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-medium">
              上游模型({upstream.models.length})
              <span className="ml-2 font-mono text-[11px] font-normal text-muted-foreground">
                {upstream.base_url}
              </span>
            </h2>
            <button
              className="text-muted-foreground transition-colors hover:text-foreground"
              onClick={() => setUpstream(null)}
            >
              <X className="size-4" />
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {upstream.models.map((m) => (
              <span
                key={m.id}
                className={cn(
                  "inline-flex items-center gap-1 rounded-sm px-2 py-1 font-mono text-[11px]",
                  m.in_catalog ? "bg-muted text-muted-foreground" : "border border-border"
                )}
              >
                {m.id}
                {m.in_catalog ? (
                  <span className="not-italic">已入库</span>
                ) : (
                  <button
                    className="text-primary transition-colors hover:underline"
                    onClick={() => importFromUpstream(m.id)}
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
      {syncMsg && !upstream && (
        <p className="text-[13px] text-muted-foreground">{syncMsg}</p>
      )}

      {!data || data.models.length === 0 ? (
        <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
          还没有模型条目;添加一条兼容 OpenAI 的端点,CC 即可经网关调用
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border bg-card">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border text-[11px] text-muted-foreground">
                <th className="px-4 py-2.5 font-medium">别名</th>
                <th className="px-4 py-2.5 font-medium">litellm_model</th>
                <th className="hidden px-4 py-2.5 font-medium md:table-cell">Base URL</th>
                <th className="px-4 py-2.5 font-medium">密钥</th>
                <th className="px-4 py-2.5 font-medium">状态</th>
                <th className="hidden px-4 py-2.5 font-medium lg:table-cell">备注</th>
                <th className="px-4 py-2.5 text-right font-medium">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.models.map((m) => (
                <tr
                  key={m.id}
                  className={cn("transition-colors hover:bg-muted/50", !m.enabled && "opacity-60")}
                >
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium">{m.alias}</span>
                      {m.is_default && <Tag tone="primary">默认</Tag>}
                      {m.is_vision && <Tag>视觉</Tag>}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[11px]">{m.litellm_model}</td>
                  <td className="hidden max-w-52 truncate px-4 py-2.5 font-mono text-[11px] text-muted-foreground md:table-cell">
                    {m.base_url || "—"}
                  </td>
                  <td className="px-4 py-2.5 text-[12px]">
                    {m.has_key ? "已配置" : <span className="text-muted-foreground">未配置</span>}
                  </td>
                  <td className="px-4 py-2.5">
                    <Tag tone={m.enabled ? "primary" : undefined}>
                      {m.enabled ? "启用" : "停用"}
                    </Tag>
                    <ProbeBadge state={probing[m.id]} />
                  </td>
                  <td className="hidden max-w-40 truncate px-4 py-2.5 text-[12px] text-muted-foreground lg:table-cell">
                    {m.remark || "—"}
                  </td>
                  <td className="px-4 py-2.5 text-right whitespace-nowrap">
                    <button
                      className="text-[12px] text-muted-foreground transition-colors hover:text-primary"
                      onClick={() => void probe(m)}
                    >
                      测
                    </button>
                    <button
                      className="ml-3 text-[12px] text-muted-foreground transition-colors hover:text-primary"
                      onClick={() => {
                        setCreating(null)
                        setEditing(m)
                      }}
                    >
                      编辑
                    </button>
                    <button
                      className="ml-3 text-[12px] text-muted-foreground transition-colors hover:text-destructive"
                      onClick={() => void remove(m)}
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
  )
}

/** 用量视图:各项目 token 消耗(CC jsonl 口径,含降级直连)。 */
function UsageView() {
  const [data, setData] = useState<UsageResponse | null>(null)
  const load = useCallback(() => {
    fetchUsage().then(setData).catch(() => {})
  }, [])
  useEffect(load, [load])
  const rows = data?.projects ?? []
  const total = data?.total
  return (
    <div className="overflow-x-auto rounded-md border border-border bg-card">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-border text-[11px] text-muted-foreground">
            <th className="px-4 py-2.5 font-medium">项目</th>
            <th className="px-4 py-2.5 font-medium">请求</th>
            <th className="px-4 py-2.5 font-medium">输入</th>
            <th className="px-4 py-2.5 font-medium">输出</th>
            <th className="hidden px-4 py-2.5 font-medium md:table-cell">缓存读</th>
            <th className="hidden px-4 py-2.5 font-medium md:table-cell">缓存写</th>
            <th className="px-4 py-2.5 font-medium">合计</th>
            <th className="hidden px-4 py-2.5 font-medium lg:table-cell">模型分布</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.length === 0 && (
            <tr>
              <td colSpan={8} className="px-4 py-14 text-center text-muted-foreground">
                还没有用量记录(发起一次对话后可查)
              </td>
            </tr>
          )}
          {rows.map((r) => (
            <tr key={r.project_key} className="transition-colors hover:bg-muted/50">
              <td className="px-4 py-2.5">
                {r.name}
                {r.project_id == null && (
                  <span className="ml-1.5 text-[10px] text-muted-foreground">(项目已删)</span>
                )}
              </td>
              <td className="px-4 py-2.5 tabular-nums">{r.requests}</td>
              <td className="px-4 py-2.5 tabular-nums">{fmtTokens(r.input_tokens)}</td>
              <td className="px-4 py-2.5 tabular-nums">{fmtTokens(r.output_tokens)}</td>
              <td className="hidden px-4 py-2.5 tabular-nums text-muted-foreground md:table-cell">
                {fmtTokens(r.cache_read)}
              </td>
              <td className="hidden px-4 py-2.5 tabular-nums text-muted-foreground md:table-cell">
                {fmtTokens(r.cache_creation)}
              </td>
              <td className="px-4 py-2.5 font-medium tabular-nums">{fmtTokens(r.total)}</td>
              <td className="hidden px-4 py-2.5 text-[11px] text-muted-foreground lg:table-cell">
                {Object.entries(r.models)
                  .map(([m, n]) => `${m}×${n}`)
                  .join(" · ")}
              </td>
            </tr>
          ))}
          {total && (
            <tr className="border-t-2 border-border bg-muted/30 font-medium">
              <td className="px-4 py-2.5">合计</td>
              <td className="px-4 py-2.5 tabular-nums">{total.requests}</td>
              <td className="px-4 py-2.5 tabular-nums">{fmtTokens(total.input_tokens)}</td>
              <td className="px-4 py-2.5 tabular-nums">{fmtTokens(total.output_tokens)}</td>
              <td className="hidden px-4 py-2.5 tabular-nums md:table-cell">
                {fmtTokens(total.cache_read)}
              </td>
              <td className="hidden px-4 py-2.5 tabular-nums md:table-cell">
                {fmtTokens(total.cache_creation)}
              </td>
              <td className="px-4 py-2.5 tabular-nums">{fmtTokens(total.total)}</td>
              <td className="hidden px-4 py-2.5 text-[11px] text-muted-foreground lg:table-cell">
                {Object.entries(total.models)
                  .map(([m, n]) => `${m}×${n}`)
                  .join(" · ")}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      <p className="border-t border-border px-4 py-2 text-[11px] text-muted-foreground">
        数据源:CC 会话转录(jsonl,含网关与直连);口径:assistant 消息 usage,同请求去重
      </p>
    </div>
  )
}

/** 网关状态条:off 灰 / starting 琥珀 / running 松绿 / failed 红,随 GET 实时反映。 */
function GatewayBar({
  gateway,
  hasEnabled,
}: {
  gateway: ModelsResponse["gateway"] | undefined
  hasEnabled: boolean
}) {
  const state = gateway?.state ?? "off"
  const cfg = {
    off: { dot: "var(--muted-foreground)", text: "未启用——添加并启用模型后自动上线" },
    starting: { dot: "var(--accent)", text: "启动中…" },
    running: {
      dot: "var(--primary)",
      text: `运行中 · 127.0.0.1:${gateway?.port ?? ""}`,
    },
    failed: { dot: "var(--destructive)", text: "网关故障——CC 已降级直连" },
  }[state] ?? { dot: "var(--muted-foreground)", text: state }

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border bg-card px-4 py-2.5 text-[13px]">
      <span
        className="inline-block size-1.5 shrink-0 rounded-full"
        style={{ background: cfg.dot }}
      />
      <span
        className={cn(
          state === "failed" && "text-destructive",
          state === "running" && "text-primary",
          state === "off" && "text-muted-foreground"
        )}
      >
        {cfg.text}
      </span>
      <span className="ml-auto flex items-center gap-1 text-[11px] text-muted-foreground">
        <Cpu className="size-3" strokeWidth={1.75} />
        LiteLLM 网关
      </span>
      {state === "off" && hasEnabled && (
        <span className="w-full font-mono text-[11px] text-muted-foreground">
          litellm 未安装:cd apps/server &&amp; uv pip install -e ".[gateway]"
        </span>
      )}
    </div>
  )
}

/** 探测结果徽标:加载中灰字 / 通=绿✓延迟 / 不通=红✗摘要(悬停看全文)。 */
function ProbeBadge({ state }: { state: "loading" | ProbeResult | undefined }) {
  if (state == null) return null
  if (state === "loading") {
    return <span className="block text-[11px] text-muted-foreground">探测中…</span>
  }
  return (
    <span
      className={cn(
        "block max-w-56 truncate text-[11px]",
        state.ok ? "text-primary" : "text-destructive"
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
        tone === "primary" ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground"
      )}
    >
      {children}
    </span>
  )
}

const EMPTY = {
  alias: "",
  litellm_model: "",
  base_url: "",
  api_key: "",
  is_default: false,
  is_vision: false,
  enabled: true,
  remark: "",
}

/** 新增态预设:同步上游「+ 入库」时预填 alias/litellm_model/base_url/remark。 */
type ModelCreatePreset = Partial<typeof EMPTY>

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
  const [f, setF] = useState(
    editing
      ? { ...EMPTY, ...editing, api_key: "" } // api_key 不回传,编辑态恒从空开始
      : { ...EMPTY, ...preset }
  )
  const [msg, setMsg] = useState("")
  const set = <K extends keyof typeof EMPTY>(k: K, v: (typeof EMPTY)[K]) =>
    setF((prev) => ({ ...prev, [k]: v }))

  async function submit() {
    if (!f.alias.trim() || !f.litellm_model.trim()) {
      setMsg("别名与 litellm_model 都要填")
      return
    }
    try {
      if (editing) {
        const body: ModelPatchBody = {
          litellm_model: f.litellm_model.trim(),
          base_url: f.base_url.trim(),
          is_default: f.is_default,
          is_vision: f.is_vision,
          enabled: f.enabled,
          remark: f.remark.trim(),
        }
        if (f.api_key) body.api_key = f.api_key // 空串即不变,不发
        await updateModel(editing.id, body)
      } else {
        await createModel({
          alias: f.alias.trim(),
          litellm_model: f.litellm_model.trim(),
          base_url: f.base_url.trim(),
          api_key: f.api_key,
          is_default: f.is_default,
          is_vision: f.is_vision,
          enabled: f.enabled,
          remark: f.remark.trim(),
        })
      }
      onDone()
    } catch (e) {
      setMsg(`${editing ? "保存" : "创建"}失败:${e instanceof Error ? e.message : "未知错误"}`)
    }
  }

  return (
    <section className="rounded-md border border-border bg-card p-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-medium">{editing ? `编辑 ${editing.alias}` : "添加模型"}</h2>
        <button
          className="text-muted-foreground transition-colors hover:text-foreground"
          onClick={onCancel}
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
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
        <label className="space-y-1 text-xs text-muted-foreground">
          litellm_model
          <Input
            className="h-8 font-mono text-xs"
            placeholder="如 openai/glm-4.6"
            value={f.litellm_model}
            onChange={(e) => set("litellm_model", e.target.value)}
          />
        </label>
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
      <div className="mt-4 flex items-center gap-2">
        <Button size="sm" className="h-8" onClick={submit}>
          {editing ? "保存" : "创建"}
        </Button>
        <Button size="sm" variant="outline" className="h-8" onClick={onCancel}>
          取消
        </Button>
        {msg && <span className="text-xs text-destructive">{msg}</span>}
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
