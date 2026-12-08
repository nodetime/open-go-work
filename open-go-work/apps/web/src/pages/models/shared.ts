/** 模型页共享逻辑(desktop/mobile 同源,只分皮):
 *  目录 CRUD、探测、上游同步、用量聚合与表单提交;两版 UI 只做渲染,禁止复制逻辑。 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react"
import {
  createModel,
  deleteModel,
  fetchModels,
  fetchUpstream,
  gatewayStart,
  gatewayStop,
  gatewaySync,
  probeModel,
  probeModelDraft,
  updateModel,
  type ModelEntryItem,
  type ModelPatchBody,
  type ModelsResponse,
  type ProbeResult,
  type UpstreamResponse,
} from "@/lib/modelsApi"
import { fetchUsage, type UsageResponse } from "@/lib/usageApi"
import { DEFAULT_PROTOCOL, joinModel, splitModel, type ModelProtocol } from "@/lib/modelProtocol"
import type { ModelsTab } from "@/lib/navViews"

/** 页面 Props 契约(desktop/mobile 共用)。IA 七起可作为设置二级页嵌入:
 *  面包屑由外壳注入、标签由 URL 受控;三个都可选,不传时行为与独立页时完全一样。 */
export interface ModelsPageProps {
  onChanged?: () => void
  /** 顶部要渲染的面包屑(设置二级页的「设置 ›」/「‹ 设置」);间距由面包屑自己带 */
  breadcrumb?: ReactNode
  /** 受控标签:由网址单向驱动(/settings/models ↔ /settings/models/usage);不传=页面自管 */
  tab?: ModelsTab
  /** 标签被点时的回调;受控模式下页面自己不改状态,只上报 */
  onTabChange?: (tab: ModelsTab) => void
}

/** 探测状态:loading 或结果(按模型 id 存)。 */
export type ProbeState = "loading" | ProbeResult

/** 表单空态(新增/编辑共用;编辑态 api_key 恒从空开始)。
 *
 *  模型不再整串手填 litellm_model,而是拆成 protocol(下拉)+ model_id(厂商模型 ID),
 *  提交/测试时由 joinModel 拼回整串——存储格式不变,后端零改动。 */
export const EMPTY_FORM = {
  alias: "",
  protocol: DEFAULT_PROTOCOL as ModelProtocol,
  model_id: "",
  base_url: "",
  api_key: "",
  is_default: false,
  is_vision: false,
  enabled: true,
  remark: "",
  context_window: "", // 字符串表单值;空/0 = 按模型名自动映射
}

export type ModelFormState = typeof EMPTY_FORM

/** 新增态预设:同步上游「+ 入库」时预填 alias/litellm_model/base_url/remark。 */
export type ModelCreatePreset = Partial<ModelFormState>

/** 网关状态文案映射:off 灰 / starting 琥珀 / running 松绿 / failed 红,随 GET 实时反映。 */
export function gatewayInfo(gateway: ModelsResponse["gateway"] | undefined): {
  state: string
  dot: string
  text: string
} {
  const state = gateway?.state ?? "off"
  switch (state) {
    case "starting":
      return { state, dot: "var(--accent)", text: "启动中…" }
    case "running":
      return { state, dot: "var(--primary)", text: `运行中 · 127.0.0.1:${gateway?.port ?? ""}` }
    case "failed":
      return { state, dot: "var(--destructive)", text: "网关故障——CC 已降级直连" }
    case "off":
      return { state, dot: "var(--muted-foreground)", text: "未启用——添加并启用模型后自动上线" }
    default:
      return { state, dot: "var(--muted-foreground)", text: state }
  }
}

/** 同步状态点(2026-12-06 表驱动):enabled 条目看网关名单三态,停用条目无点。
 *  synced=true 绿(已生效)/ false 黄(已落账未同步,对账自愈)/ null 灰(未知)。 */
export function syncDot(m: ModelEntryItem): {
  dot: string
  title: string
} | null {
  if (!m.enabled) return null
  if (m.synced === true)
    return { dot: "var(--primary)", title: "已在网关生效" }
  if (m.synced === false)
    return { dot: "var(--accent)", title: "已保存未同步网关——点「同步」或等下次对账" }
  return { dot: "var(--muted-foreground)", title: "同步状态未知(local 模式或网关不可达)" }
}

/** 模型页主逻辑:tab 切换、目录加载、增删改、探测、上游同步。
 *  tab 受控(设置二级页传 tab + onTabChange)时读入参、点击只上报;
 *  不传则页面自管——两种用法都走同一个 setTab,渲染层不感知。 */
export function useModelsCatalog(
  onChanged?: () => void,
  controlledTab?: ModelsTab,
  onTabChange?: (tab: ModelsTab) => void,
) {
  const [ownTab, setOwnTab] = useState<ModelsTab>("models")
  // 受控时 URL 是唯一真相;ownTab 照常跟着点,但不读,免得切回自管时对不上
  const tab = controlledTab ?? ownTab
  const setTab = (t: ModelsTab) => {
    setOwnTab(t)
    onTabChange?.(t)
  }
  const [data, setData] = useState<ModelsResponse | null>(null)
  const [editing, setEditing] = useState<ModelEntryItem | null>(null)
  const [creating, setCreating] = useState<ModelCreatePreset | null>(null)
  const [probing, setProbing] = useState<Record<number, ProbeState>>({})
  const [upstream, setUpstream] = useState<UpstreamResponse | null>(null)
  const [syncMsg, setSyncMsg] = useState("")
  const [gwBusy, setGwBusy] = useState(false)
  const [gwMsg, setGwMsg] = useState("")

  const load = useCallback(() => {
    fetchModels().then(setData).catch(() => {})
  }, [])
  useEffect(load, [load])
  // 微信内置浏览器切后台冻结轮询,回前台旧状态(如「启动中」)挂着不刷——
  // visibilitychange 回前台立即重拉(2026-10-27 用户截图实报)
  useEffect(() => {
    const onVisible = () => document.visibilityState === "visible" && load()
    document.addEventListener("visibilitychange", onVisible)
    return () => document.removeEventListener("visibilitychange", onVisible)
  }, [load])

  const formOpen = creating != null || editing != null
  const hasEnabled = data?.models.some((m) => m.enabled) ?? false

  const closeForm = () => {
    setCreating(null)
    setEditing(null)
  }
  /** 打开新增表单(可带预填预设)。 */
  const startCreate = (preset?: ModelCreatePreset) => {
    setEditing(null)
    setCreating(preset ?? {})
  }
  const startEdit = (m: ModelEntryItem) => {
    setCreating(null)
    setEditing(m)
  }
  const closeUpstream = () => setUpstream(null)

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
    const baseUrl = upstream?.base_url ?? ""
    setUpstream(null)
    setEditing(null)
    setCreating({
      alias: id,
      // 上游同步默认按 Anthropic 协议入库(与此前 `anthropic/${id}` 行为一致);
      // 表单里可改协议下拉
      protocol: DEFAULT_PROTOCOL,
      model_id: id,
      base_url: baseUrl,
      remark: "自上游同步",
    })
  }

  /** 手动启/停网关:start 最长等 30s 健康检查;结束刷新目录与提示。 */
  async function gwPower(on: boolean) {
    setGwBusy(true)
    setGwMsg("")
    try {
      const r = on ? await gatewayStart() : await gatewayStop()
      if (on && r.state === "off") {
        setGwMsg("启动未成功:litellm 未安装或无启用条目")
      }
    } catch (e) {
      setGwMsg(e instanceof Error ? e.message : "操作失败")
    } finally {
      setGwBusy(false)
      load()
    }
  }

  /** 手动对账(2026-12-06 表驱动,D3 c):目录投影进网关 DB,结果照实提示。 */
  async function gwSyncNow() {
    setGwBusy(true)
    setGwMsg("")
    try {
      const r = await gatewaySync()
      const parts: string[] = []
      if (r.synced.length) parts.push(`写入 ${r.synced.length}`)
      if (r.removed.length) parts.push(`下架 ${r.removed.length}`)
      setGwMsg(
        r.failed.length
          ? `对账完成(${parts.join(" · ") || "无变化"});失败:${r.failed.join("、")}`
          : `对账完成:${parts.join(" · ") || "网关已是最新"}`,
      )
    } catch (e) {
      setGwMsg(e instanceof Error ? e.message : "对账失败")
    } finally {
      setGwBusy(false)
      load()
    }
  }

  return {
    tab,
    setTab,
    data,
    hasEnabled,
    editing,
    creating,
    probing,
    upstream,
    syncMsg,
    gwBusy,
    gwMsg,
    formOpen,
    closeForm,
    closeUpstream,
    startCreate,
    startEdit,
    reload: load,
    remove,
    probe,
    syncUpstream,
    importFromUpstream,
    gwPower,
    gwSyncNow,
  }
}

/** 用量视图逻辑:拉取 + 全局折线四维逐日聚合 + 项目下钻选中态
 *  + 模型/供应商筛选(2026-12-06 细化:聚合与单模型曲线切换)。 */
export function useUsageData() {
  const [data, setData] = useState<UsageResponse | null>(null)
  const [picked, setPicked] = useState<string | null>(null)
  /** 曲线筛选:""=全部聚合 | "vendor:智谱" | "model:glm-5.3" */
  const [pickedModel, setPickedModel] = useState("")
  const load = useCallback(() => {
    fetchUsage().then(setData).catch(() => {})
  }, [])
  useEffect(load, [load])

  const projects = data?.projects ?? []
  const modelRows = useMemo(
    () => [...(data?.models ?? [])].sort((a, b) => b.total - a.total),
    [data],
  )
  const total = data?.total
  /** 供应商聚合(按模型行的 vendor 分组):标签 + 总量,供应商 chips 的数据源。 */
  const vendors = useMemo(() => {
    const by = new Map<string, { name: string; total: number; requests: number }>()
    for (const m of modelRows) {
      const name = m.vendor || "其他"
      const v = by.get(name) ?? { name, total: 0, requests: 0 }
      v.total += m.total
      v.requests += m.requests
      by.set(name, v)
    }
    return [...by.values()].sort((a, b) => b.total - a.total)
  }, [modelRows])
  /** 行列表的 daily 四维逐日求和(projects 聚合/供应商聚合/单模型共用)。 */
  const sumDaily = (
    rows: { daily?: { date: string; input_tokens?: number; output_tokens?: number; cache_read?: number; cache_creation?: number; total: number }[] }[],
  ) => {
    const dims = ["input_tokens", "output_tokens", "cache_read", "cache_creation"] as const
    const byDate = new Map<string, Record<string, number>>()
    for (const p of rows)
      for (const d of p.daily ?? []) {
        const row = byDate.get(d.date) ?? { total: 0 }
        for (const dim of dims) row[dim] = (row[dim] ?? 0) + (d[dim] ?? 0)
        row.total += d.total
        byDate.set(d.date, row)
      }
    return [...byDate.entries()]
      .sort((a, b) => (a[0] < b[0] ? -1 : 1))
      .map(([date, v]) => ({ date, ...v }))
  }
  const daily = useMemo(() => {
    if (pickedModel.startsWith("vendor:")) {
      const name = pickedModel.slice(7)
      return sumDaily(modelRows.filter((m) => (m.vendor || "其他") === name))
    }
    if (pickedModel.startsWith("model:")) {
      return sumDaily(modelRows.filter((m) => m.name === pickedModel.slice(6)))
    }
    return sumDaily(projects)
  }, [pickedModel, modelRows, projects])
  const cacheRate =
    total && total.total > 0 ? Math.round((total.cache_read / total.total) * 100) : 0
  const active = projects.find((p) => p.project_key === picked) ?? null
  /** 当前筛选的展示名(折线标题用)。 */
  const pickedLabel = pickedModel.startsWith("vendor:")
    ? `${pickedModel.slice(7)}(供应商聚合)`
    : pickedModel.startsWith("model:")
      ? pickedModel.slice(6)
      : "全部(聚合)"

  return {
    data, projects, modelRows, vendors, total, daily, cacheRate,
    picked, setPicked, active,
    pickedModel, setPickedModel, pickedLabel,
  }
}

/** 新增/编辑表单逻辑:字段状态 + 校验 + 提交(编辑态 api_key 留空=保持不变)。 */
export function useModelForm(
  editing: ModelEntryItem | null,
  preset: ModelCreatePreset | undefined,
  onDone: () => void,
) {
  const [f, setF] = useState<ModelFormState>(() => {
    // 编辑态:把存储的整串反解成 协议 + 模型 ID。
    // 认不出前缀的老数据(自定义 provider 等)不强行改写——原串完整放进 model_id,
    // 提交时有原值保护(见 litellmModel),用户不动它就不会变。
    const split = splitModel(editing?.litellm_model)
    if (editing) {
      // 只带表单需要的列——不整条 ...editing:那会把 id / has_key / synced / 存储整串
      // litellm_model 等非表单键混进状态(类型能过,但状态里留着一堆没人读的脏键)
      return {
        ...EMPTY_FORM,
        alias: editing.alias,
        base_url: editing.base_url,
        is_default: editing.is_default,
        is_vision: editing.is_vision,
        enabled: editing.enabled,
        remark: editing.remark,
        protocol: split.protocol,
        model_id: split.modelId,
        api_key: "", // api_key 不回传,编辑态恒从空开始
        context_window: editing.context_window ? String(editing.context_window) : "",
      }
    }
    // 新增态:preset 已是 协议 + 模型 ID 形态(见 importFromUpstream)
    return { ...EMPTY_FORM, ...preset }
  })
  const [msg, setMsg] = useState("")
  const set = <K extends keyof ModelFormState>(k: K, v: ModelFormState[K]) =>
    setF((prev) => ({ ...prev, [k]: v }))
  /** 批量更新(协议 + 模型 ID 这类成组的字段用)。 */
  const patch = (p: Partial<ModelFormState>) => setF((prev) => ({ ...prev, ...p }))

  /** 编辑态原始整串:反解时认不出协议的写法,提交要原样带回,不能被拼接改写。 */
  const storedRaw = editing?.litellm_model ?? ""
  const storedRecognized = splitModel(storedRaw).recognized

  /** 当前表单对应的 litellm_model 整串。
   *
   *  老数据认不出协议、且用户没改模型 ID → 原样返回存储值(不丢数据、不改写);
   *  其余情况一律按 协议 + 模型 ID 拼接。 */
  const litellmModel = (): string => {
    if (editing && !storedRecognized && f.model_id.trim() === storedRaw.trim()) return storedRaw
    return joinModel(f.protocol, f.model_id)
  }

  async function submit() {
    const lm = litellmModel()
    if (!f.alias.trim() || !lm) {
      setMsg(!f.alias.trim() ? "别名要填" : "模型 ID 要填(厂商的真实模型名,如 glm-5.4)")
      return
    }
    // 用户把整串填进了「模型 ID」栏(如 anthropic/glm-5.4):提示而不是静默拼成双重前缀
    if (splitModel(f.model_id).recognized) {
      setMsg(`「模型 ID」里不用再带协议前缀:协议已在左边选了,这里只填 ${splitModel(f.model_id).modelId || "模型名"}`)
      return
    }
    try {
      if (editing) {
        const body: ModelPatchBody = {
          litellm_model: lm,
          base_url: f.base_url.trim(),
          is_default: f.is_default,
          is_vision: f.is_vision,
          enabled: f.enabled,
          remark: f.remark.trim(),
          context_window: Math.max(0, parseInt(f.context_window, 10) || 0),
        }
        if (f.api_key) body.api_key = f.api_key // 空串即不变,不发
        await updateModel(editing.id, body)
      } else {
        await createModel({
          alias: f.alias.trim(),
          litellm_model: lm,
          base_url: f.base_url.trim(),
          api_key: f.api_key,
          is_default: f.is_default,
          is_vision: f.is_vision,
          enabled: f.enabled,
          remark: f.remark.trim(),
          context_window: Math.max(0, parseInt(f.context_window, 10) || 0),
        })
      }
      onDone()
    } catch (e) {
      setMsg(`${editing ? "保存" : "创建"}失败:${e instanceof Error ? e.message : "未知错误"}`)
    }
  }

  /** 表单直测(保存前):用当前表单值打上游;编辑态 key 留空借库存凭据。 */
  const [testState, setTestState] = useState<ProbeState | null>(null)
  async function test() {
    const lm = litellmModel()
    if (!lm) {
      setTestState({ ok: false, latency_ms: 0, detail: "模型 ID 要先填(如 glm-5.4)" })
      return
    }
    setTestState("loading")
    try {
      setTestState(
        await probeModelDraft({
          id: editing?.id,
          litellm_model: lm,
          base_url: f.base_url.trim(),
          api_key: f.api_key,
        }),
      )
    } catch (e) {
      setTestState({
        ok: false,
        latency_ms: 0,
        detail: e instanceof Error ? e.message : "未知错误",
      })
    }
  }

  return { f, set, patch, msg, submit, test, testState }
}
