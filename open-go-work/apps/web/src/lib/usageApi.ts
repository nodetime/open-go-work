/** token 用量 API:数据源 CC jsonl(含降级直连),口径 = assistant message.usage。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface DailyPoint {
  date: string
  input_tokens?: number
  output_tokens?: number
  cache_read?: number
  cache_creation?: number
  total: number
}

export interface SessionUsage {
  cc_session_id: string
  title: string
  requests: number
  total: number
}

export interface UsageRow {
  project_key: string
  project_id: number | null
  name: string
  requests: number
  input_tokens: number
  output_tokens: number
  cache_read: number
  cache_creation: number
  total: number
  models: Record<string, number>
  vendor?: string // 模型行的供应商标签(model_config.base_url 域名推导)
  daily?: DailyPoint[]
  sessions?: SessionUsage[]
}

export interface HeatCell {
  date: string
  hour: number
  total: number
}

export interface UsageResponse {
  projects: UsageRow[]
  total: UsageRow
  models?: UsageRow[] // 2026-12-06 细化:按模型聚合(带 vendor + daily 四维)
  heatmap?: HeatCell[]
}

export interface UsageContext {
  context_tokens: number
  requests: number
  input_tokens: number
  output_tokens: number
  cache_read: number
  model: string
  /** 构成明细(弹卡):历史估算 / 系统与工具推算 / 最大轮次 top5 */
  history_tokens?: number
  fixed_tokens?: number
  breakdown?: { label: string; tokens: number }[]
  /** 模型上下文窗口(水位环分母,后端按模型名映射,默认 200k) */
  context_limit?: number
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

/** 全局用量:各项目 + 合计(pN 自动映射项目名)。 */
export function fetchUsage(): Promise<UsageResponse> {
  return getJson<UsageResponse>("/api/usage")
}

/** 单会话:当前上下文占用 + 累计消耗(输入框右下角图标)。 */
export function fetchUsageContext(ccSessionId: string): Promise<UsageContext> {
  return getJson<UsageContext>(`/api/usage/context?cc=${encodeURIComponent(ccSessionId)}`)
}

/** 千分位缩写:1234 → 1.2k,5678901 → 5.7m。 */
export function fmtTokens(n: number): string {
  if (n < 1000) return `${n}`
  if (n < 1_000_000) return `${(n / 1000).toFixed(1)}k`
  return `${(n / 1_000_000).toFixed(1)}m`
}

// ---------------- token 质量指标(P1.5,2026-12-06) ----------------

/** 一组轮次的时序分布(服务端 domain.usage.quality_stat 同构)。
 *  p99/avg 为 2026-12-06 丰富化新增;旧服务端不返回时 undefined,展示层要兜。 */
export interface QualityStat {
  samples: number
  /** 三指标 × 四统计量;null = 无有效样本(不是 0——glm-5.3 等模型部分链路
   *  不记 start 事件,排队值 100% 缺失),界面显示「—」 */
  ttft_p50_ms: number | null
  ttft_p95_ms: number | null
  ttft_p99_ms: number | null
  ttft_avg_ms: number | null
  queue_p50_ms: number | null
  queue_p95_ms: number | null
  queue_p99_ms: number | null
  queue_avg_ms: number | null
  gen_p50_ms: number | null
  gen_p95_ms: number | null
  gen_p99_ms: number | null
  gen_avg_ms: number | null
  tps_p50: number | null
  output_p50: number | null
}

export interface QualityDaily {
  date: string
  samples: number
  ttft_p50_ms: number
}

export interface HistBucket {
  label: string
  lo_ms: number
  count: number
}

/** 时序直方图:对数分桶 + P50/P95/P99 参考线(服务端已算好,前端只画)。 */
export interface LatencyHistogram {
  buckets: HistBucket[]
  /** null = 该组无有效样本(不画参考线) */
  p50_ms: number | null
  p95_ms: number | null
  p99_ms: number | null
  samples: number
}

export interface BreakdownSlice {
  name: string
  value: number
  requests?: number
  vendor?: string
}

export interface QualityResponse {
  overall: QualityStat
  models: Record<string, QualityStat>
  daily: QualityDaily[]
  hist_ttft?: LatencyHistogram
  hist_ttft_by_model?: Record<string, LatencyHistogram>
  hist_gen?: LatencyHistogram
  hist_gen_by_model?: Record<string, LatencyHistogram>
  /** 饼图构成三视角(按量降序,零值不出) */
  breakdown?: {
    by_vendor: BreakdownSlice[]
    by_model: BreakdownSlice[]
    by_dim: BreakdownSlice[]
  }
}

/** 近 30 天 token 质量:首 token 延迟/排队/生成/吞吐(turn_event 时序口径)。 */
export async function fetchUsageQuality(): Promise<QualityResponse> {
  const res = await fetch("/api/usage/quality", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as QualityResponse
}

/** 毫秒 → 人话(秒级保留 1 位;超分钟带分)。 */
export function fmtMs(ms: number | null | undefined): string {
  // null/undefined = 无有效样本(服务端「没有」≠「零」语义)→ 「—」;
  // 0 同样显示「—」(0ms 的时延物理上不存在,不必与缺失区分)
  if (ms == null || ms <= 0) return "—"
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.floor(ms / 60_000)}分${Math.round((ms % 60_000) / 1000)}秒`
}
