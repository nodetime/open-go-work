/** 命脉灯数据口(ADR-005):首拉 + 30s 轮询(OSS 探针后端还有 300s 缓存)。
 *  概览退役后由 App(左栏底部状态区)消费(IA 六定稿);元数据在
 *  features/vitals/meta.ts,两处分工与惯例一致(hook 归 hooks,纯函数归 meta)。 */
import { useEffect, useState } from "react"
import { getKey } from "@/lib/api"
import type { Vitals } from "@/features/vitals/meta"

export function useVitals(): Vitals | null {
  const [v, setV] = useState<Vitals | null>(null)
  useEffect(() => {
    const tick = () =>
      fetch("/api/vitals", { headers: { "X-Admin-Key": getKey() } })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => d && setV(d))
        .catch(() => {})
    tick()
    // 30s:OSS 探针后端还有 300s 缓存;页面隐藏整跳(2026-12-11 网络瘦身)
    const t = setInterval(() => {
      if (!document.hidden) tick()
    }, 30000)
    return () => clearInterval(t)
  }, [])
  return v
}
