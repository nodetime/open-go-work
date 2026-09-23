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
}

export interface ModelsResponse {
  gateway: { state: string; port: number }
  models: ModelEntryItem[]
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

/** 模型目录 + 网关状态一屏取全(api_key 永不回传,has_key 仅表示已配置)。 */
export function fetchModels(): Promise<ModelsResponse> {
  return getJson<ModelsResponse>("api/models")
}
