/** 会话资源轮询(D2/D3):chip 概要 10s 低频;弹层打开提频 2s,关闭即退。
 *
 * 空闲态(active:false)取 last 概要——「池已回收,最近值」。
 */
import { useEffect, useRef, useState } from "react"

import { fetchSessionResources, type SessionResources } from "@/lib/resourcesApi"

export function useSessionResources(sessionId: number | null) {
  const [data, setData] = useState<SessionResources | null>(null)
  const [open, setOpen] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    if (sessionId == null) {
      setData(null)
      return
    }
    let alive = true
    const tick = () => {
      fetchSessionResources(sessionId)
        .then((d) => alive && setData(d))
        .catch(() => {}) // 401 由全局轮询兜底;瞬时失败保旧值
    }
    tick()
    // 2026-12-11 网络瘦身:页面隐藏整跳;弹层开着 2s(实时看 CPU/内存),
    // 关着 60s 对账(没有人在看)
    timer.current = window.setInterval(() => {
      if (!document.hidden) tick()
    }, open ? 2000 : 60000)
    return () => {
      alive = false
      window.clearInterval(timer.current)
    }
  }, [sessionId, open])

  // 概要值:chip 一眼知冷热(空闲态取最近值)
  const cur = data?.active
    ? data
    : data?.last ?? null
  const summary = cur
    ? `${Math.round(cur.cpu_pct ?? 0)}% · ${fmtMB(cur.rss_mb ?? 0)}`
    : null
  return { data, summary, open, setOpen }
}

export function fmtMB(mb: number): string {
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)}G` : `${Math.round(mb)}M`
}
