/** IM 页 API 客户端(/api/im/*)。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { ImEndpoint } from "@/lib/imModel"

export async function fetchImEndpoints(): Promise<ImEndpoint[]> {
  const res = await fetch("/api/im/endpoints", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as ImEndpoint[]
}
