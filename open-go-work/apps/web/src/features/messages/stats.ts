/** 消息页统计条(IA 六定稿:概览退役,统计并入消息头)。
 *  纯派生:StatusResponse → 四数行(收到/回复/失败/排队),供 desktop/mobile
 *  两皮同源渲染;status 未到给 null,头一拍不渲染条。 */
import type { StatusResponse } from "@/lib/api"

export interface StatsRow {
  received: number
  replied: number
  failed: number
  queued: number
}

export function statsFrom(status: StatusResponse | null): StatsRow | null {
  if (status == null) return null
  const { received = 0, replied = 0, failed = 0 } = status.stats ?? {}
  return { received, replied, failed, queued: status.queue_size ?? 0 }
}
