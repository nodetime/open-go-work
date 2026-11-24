/** 视口分流(desktop/mobile 双版本架构):<768px 即移动。
 *  组件层按此选版本;共享逻辑(lib/hooks)不分家,只分皮。 */
import { useEffect, useState } from "react"

export function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(max-width: 767px)").matches
  )
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 767px)")
    const on = (e: MediaQueryListEvent) => setMobile(e.matches)
    mq.addEventListener("change", on)
    return () => mq.removeEventListener("change", on)
  }, [])
  return mobile
}
