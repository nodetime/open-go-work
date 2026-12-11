/** 侧栏的会话活动状态:/ws/hub 指纹一变立即拉,60s 对账兜底(与项目列表同一套节奏)。
 *  拉取失败保留上一份(状态点不因一次抖动全灭),401 交给全局 KeyGate 流程。 */
import { useEffect, useState } from "react"
import { fetchSessionActivity } from "@/lib/activityApi"
import type { Activity } from "@/lib/sidebarModel"
import { onHubChange } from "@/hooks/useHubSocket"

const RECONCILE_MS = 60_000
const EMPTY: Activity = { running: [], waiting: [] }

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((v, i) => v === b[i])

export function useSessionActivity(): Activity {
  const [activity, setActivity] = useState<Activity>(EMPTY)
  useEffect(() => {
    let alive = true
    const pull = () => {
      if (document.hidden) return
      fetchSessionActivity()
        .then((next) => {
          if (!alive) return
          // 内容没变就不换引用,免得整棵树无谓重渲染
          setActivity((prev) =>
            sameList(prev.running, next.running) && sameList(prev.waiting, next.waiting) ? prev : next,
          )
        })
        .catch(() => {})
    }
    pull()
    const timer = window.setInterval(pull, RECONCILE_MS)
    const off = onHubChange(pull)
    document.addEventListener("visibilitychange", pull)
    return () => {
      alive = false
      window.clearInterval(timer)
      off()
      document.removeEventListener("visibilitychange", pull)
    }
  }, [])
  return activity
}
