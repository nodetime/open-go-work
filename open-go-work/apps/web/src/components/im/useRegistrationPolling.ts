/** 扫码接入等待期的轮询:状态为 waiting 时每 2 秒拉一次,绑定成功回调一次。
 *  飞书与钉钉卡片共用;卸载后不再回写状态(aliveRef 由调用方持有)。 */
import { useEffect } from "react"
import type { MutableRefObject } from "react"

const POLL_MS = 2000

export interface RegistrationLike {
  state: string
}

export function useRegistrationPolling<T extends RegistrationLike>(options: {
  state: string
  waiting: boolean
  aliveRef: MutableRefObject<boolean>
  fetchStatus: () => Promise<T>
  onUpdate: (next: T) => void
  onBound: () => void
}): void {
  const { state, waiting, aliveRef, fetchStatus, onUpdate, onBound } = options
  useEffect(() => {
    if (!waiting) return
    const timer = window.setInterval(() => {
      fetchStatus()
        .then((next) => {
          if (!aliveRef.current) return
          onUpdate(next)
          if (next.state === "bound") onBound()
        })
        .catch(() => {})
    }, POLL_MS)
    return () => window.clearInterval(timer)
    // state 变化(waiting -> 其他)要重建定时器;回调由调用方保证稳定
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state, waiting])
}
