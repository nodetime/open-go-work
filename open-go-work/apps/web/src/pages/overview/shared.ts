/** 概览页共享逻辑(desktop/mobile 同源,只分皮):
 *  命脉灯轮询、状态文案、灯位派生与页面 Props 契约;两版 UI 只做渲染,禁止复制逻辑。 */
import { useEffect, useState } from "react"
import { getKey, type MessageRecord, type StatusResponse } from "@/lib/api"
import type { Project } from "@/lib/projectsApi"
import { fmtUptime } from "@/App"

/** 命脉灯(ADR-005):一进一出——微信通道/OSS 交付;红灯=断命脉。 */
export interface Vitals {
  wechat: "ok" | "bad"
  oss: { state: "ok" | "invalid" | "blocked" | "unset" | "unknown"; detail: string }
}

/** 页面 Props 契约:App.tsx 传入,两版共用。 */
export interface OverviewProps {
  status: StatusResponse | null
  records: MessageRecord[]
  projects: Project[]
  onOpenProject: (id: number) => void
  onOpenMessages: () => void
}

/** 命脉灯数据口:首拉 + 30s 轮询(OSS 探针后端还有 300s 缓存)。 */
export function useVitals(): Vitals | null {
  const [v, setV] = useState<Vitals | null>(null)
  useEffect(() => {
    const tick = () =>
      fetch("/api/vitals", { headers: { "X-Admin-Key": getKey() } })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => d && setV(d))
        .catch(() => {})
    tick()
    const t = setInterval(tick, 30000) // 30s:OSS 探针后端还有 300s 缓存
    return () => clearInterval(t)
  }, [])
  return v
}

/** 灯位派生:微信通道 / OSS 交付,红灯时附备注文案。 */
export function vitalLamps(v: Vitals | null) {
  return [
    { key: "微信通道", ok: v?.wechat === "ok", note: v?.wechat === "ok" ? "接单中" : "离线" },
    { key: "OSS 交付", ok: v?.oss.state === "ok", note: v ? v.oss.state : "…" },
  ]
}

/** 标题下的状态行:最近错误优先,否则报持续工作时长。 */
export function statusCaption(status: StatusResponse | null): string {
  return status
    ? status.last_error
      ? `最近错误:${status.last_error}`
      : `机器人已持续工作 ${fmtUptime(status.uptime_sec ?? 0)}`
    : "正在获取状态"
}
