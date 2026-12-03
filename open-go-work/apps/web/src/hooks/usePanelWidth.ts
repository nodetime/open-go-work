/** 可拖栏宽 hook(2026-12-04,左中右三栏通用):
 *  anchor="left" = 栏贴屏幕左(把手在右缘,光标右移变宽);
 *  anchor="right" = 栏贴主区右(把手在左缘,光标左移变宽)。
 *  宽度记忆 localStorage,双击复位默认;夹取 [min,max]。
 *  纯指针事件(setPointerCapture),移动端不用(全屏抽屉无需调宽)。 */
import { useCallback, useRef, useState } from "react"

export interface PanelWidthOpts {
  storageKey: string
  def?: number
  min?: number
  max?: number
  anchor: "left" | "right"
  /** 栏外还有多少兄弟占宽(把手到视口边的固定开销,默认 8)。 */
  margin?: number
}

export function usePanelWidth(opts: PanelWidthOpts) {
  const { storageKey, def = 288, min = 200, max = 640, anchor, margin = 8 } = opts
  const [width, setWidth] = useState(() => {
    const n = Number(localStorage.getItem(storageKey))
    return Number.isFinite(n) && n >= min && n <= max ? n : def
  })
  const dragging = useRef(false)

  const onPointerDown = useCallback((e: React.PointerEvent<HTMLElement>) => {
    dragging.current = true
    e.currentTarget.setPointerCapture(e.pointerId)
  }, [])

  const onPointerMove = useCallback(
    (e: React.PointerEvent<HTMLElement>) => {
      if (!dragging.current) return
      const raw =
        anchor === "left" ? e.clientX - margin : window.innerWidth - e.clientX - margin
      setWidth(Math.min(max, Math.max(min, raw)))
    },
    [anchor, margin, min, max],
  )

  const onPointerUp = useCallback(() => {
    if (!dragging.current) return
    dragging.current = false
    // 读取最新宽度落盘:函数式 setState 的副作用侧信道
    setWidth((w) => {
      localStorage.setItem(storageKey, String(w))
      return w
    })
  }, [storageKey])

  const onDoubleClick = useCallback(() => {
    setWidth(def)
    localStorage.setItem(storageKey, String(def))
  }, [storageKey, def])

  return { width, setWidth, handleProps: { onPointerDown, onPointerMove, onPointerUp, onDoubleClick } }
}

/** 把手本体:竖条,贴栏的 anchor 侧外缘。 */
export function panelHandleCls(anchor: "left" | "right"): string {
  return [
    "absolute top-0 z-10 h-full w-2 cursor-col-resize touch-none hover:bg-primary/20",
    anchor === "left" ? "-right-1" : "-left-1",
  ].join(" ")
}
