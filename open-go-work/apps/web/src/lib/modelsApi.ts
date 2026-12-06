/** 模型目录 + LiteLLM 网关 API 客户端。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface ModelEntryItem {
  id: number
  alias: string
  litellm_model: string
  base_url: string
  has_key: boolean
  is_default: boolean
  is_vision: boolean
  enabled: boolean
  remark: string
  context_window: number // 上下文窗口(token);0 = 自动映射
  synced?: boolean | null // 2026-12-06 表驱动:是否已在网关名单(null=未知/local 不适用)
}

export interface ModelsResponse {
  gateway: { state: string; port: number }
  models: ModelEntryItem[]
}

export interface ModelCreateBody {
  alias: string
  litellm_model: string
  base_url?: string
  api_key?: string
  is_default?: boolean
  is_vision?: boolean
  enabled?: boolean
  remark?: string
  context_window?: number
}

export type ModelPatchBody = Partial<Omit<ModelCreateBody, "alias">>

/** 单模型探测:2xx 即通(思考模型不吐字也算链路通),detail 带错误摘要。 */
export interface ProbeResult {
  ok: boolean
  latency_ms: number
  detail: string
}

export interface UpstreamModel {
  id: string
  in_catalog: boolean
}

export interface UpstreamResponse {
  base_url: string
  models: UpstreamModel[]
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

async function sendJson<T>(method: string, url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
    body: JSON.stringify(body), // undefined 字段自动丢弃;null 字段绝不产生
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(await errText(res))
  return (await res.json()) as T
}

/** 后端错误体 FastAPI 风格:HTTPException 的 detail 为字符串,422 校验为数组。 */
async function errText(res: Response): Promise<string> {
  try {
    const data = (await res.json()) as { detail?: unknown }
    if (typeof data.detail === "string") return data.detail
    if (Array.isArray(data.detail)) {
      const first = data.detail[0] as { msg?: string } | undefined
      if (first?.msg) return first.msg
    }
  } catch {
    /* 响应体非 JSON,退回状态码 */
  }
  return `HTTP ${res.status}`
}

/** 模型目录 + 网关状态一屏取全(api_key 永不回传,has_key 仅表示已配置)。 */
export function fetchModels(): Promise<ModelsResponse> {
  return getJson<ModelsResponse>("/api/models")
}

/** 新增模型条目;置默认/视觉位时收回旧行唯一位,后网关热重启。 */
export function createModel(body: ModelCreateBody): Promise<ModelEntryItem> {
  return sendJson<ModelEntryItem>("POST", "/api/models", body)
}

/** 部分更新:只传要改的字段(显式 null 后端一律 422,不得发送);api_key 空串=不变。 */
export function updateModel(id: number, body: ModelPatchBody): Promise<ModelEntryItem> {
  return sendJson<ModelEntryItem>("PATCH", `/api/models/${id}`, body)
}

/** 删除模型条目(密钥随行删除,唯一的清 key 通道);后网关热重启。 */
export async function deleteModel(id: number): Promise<void> {
  await sendJson<{ ok: boolean }>("DELETE", `/api/models/${id}`, {})
}

/** 探测单条可用性:直打上游(不依赖网关状态);只读,不动网关。 */
/** 按需查看单条模型密钥明文(小眼睛;列表接口照旧永不回传)。 */
export async function fetchModelKey(id: number): Promise<string> {
  const res = await fetch(`/api/models/${id}/key`, {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return ((await res.json()) as { api_key: string }).api_key
}

export function probeModel(id: number): Promise<ProbeResult> {
  return sendJson<ProbeResult>("POST", `/api/models/${id}/probe`, {})
}

/** 表单直测(保存前):id 带上且 key 留空时后端借库存凭据。 */
export function probeModelDraft(body: {
  id?: number
  litellm_model: string
  base_url?: string
  api_key?: string
}): Promise<ProbeResult> {
  return sendJson<ProbeResult>("POST", "/api/models/probe", body)
}

export type GatewayStatusDto = ModelsResponse["gateway"]

/** 手动启动网关(幂等;start 要等健康检查,最长约 30s)。 */
export function gatewayStart(): Promise<GatewayStatusDto> {
  return sendJson<GatewayStatusDto>("POST", "/api/gateway/start", {})
}

/** 手动停止网关:CC 链路降级直连,解读类功能走直连通道。 */
export function gatewayStop(): Promise<GatewayStatusDto> {
  return sendJson<GatewayStatusDto>("POST", "/api/gateway/stop", {})
}

/** 手动对账结果(2026-12-06 表驱动):三张名单照实展示,失败不掩。 */
export interface GatewaySyncDto {
  state: string
  port: number
  synced: string[]
  removed: string[]
  failed: string[]
}

/** 手动对账:把模型目录(enabled)全量投影进网关 DB,热生效零重启。 */
export function gatewaySync(): Promise<GatewaySyncDto> {
  return sendJson<GatewaySyncDto>("POST", "/api/gateway/sync", {})
}

/** 拉上游最新模型列表:凭据取首个带凭据的启用条目;in_catalog 标注是否已入库。 */
export function fetchUpstream(): Promise<UpstreamResponse> {
  return getJson<UpstreamResponse>("/api/models/upstream")
}
