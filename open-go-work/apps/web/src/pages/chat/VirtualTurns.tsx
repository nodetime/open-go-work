/** 长会话消息流虚拟化(@tanstack/react-virtual)。
 *
 * 设计:短会话(<VIRTUALIZE_MIN)原样全渲染,与既有行为零差异;长会话
 * 才切虚拟行——绝对定位 + translateY,只挂可见窗口±overscan。
 *
 * 为什么侵入面这么小:吸底跟随/首跳/触顶加载/贴底探测全部锚在
 * scrollElement 的 scrollTop/scrollHeight 与列表后哨兵(endRef)上,
 * 虚拟容器只是中间一段变高度的内容,这些机制天然兼容。
 *
 * 目录轨兜底:虚拟化下未挂载的行没有 DOM,rail 的 querySelector
 * [data-turn-idx] 落空时 dispatch ogw:jump-turn(挂在滚动元素上),
 * 这里用 scrollToIndex 接住并补 scroll-mt 等效留白。 */
import { useEffect } from "react"
import type { RefObject } from "react"
import { useVirtualizer } from "@tanstack/react-virtual"
import type { Turn } from "@/lib/turns"
import { estimateTurnSize, turnItemKey } from "./turnVirtual"

const OVERSCAN = 8
/** 行间距,与消息列 space-y-4(1rem)同款;虚拟化时 gap 由 virtualizer 提供 */
const ROW_GAP = 16
/** scrollToIndex 后的顶沿留白,等效全渲染路径的 scroll-mt-5 */
const SCROLL_MT = 20

export function VirtualTurns({
  turns,
  scrollRef,
  keyPrefix,
  renderRow,
}: {
  turns: Turn[]
  scrollRef: RefObject<HTMLDivElement | null>
  keyPrefix: string
  renderRow: (t: Turn, i: number) => React.ReactNode
}) {
  const virtualizer = useVirtualizer({
    count: turns.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (i) => estimateTurnSize(turns[i]),
    overscan: OVERSCAN,
    gap: ROW_GAP,
    getItemKey: (i) => turnItemKey(turns[i], i, keyPrefix),
  })

  // 目录轨跳转兜底(监听挂在滚动元素上,与 rail 的 scrollRef 同源)
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onJump = (ev: Event) => {
      const idx = (ev as CustomEvent<{ index: number }>).detail?.index
      if (idx == null || idx < 0 || idx >= turns.length) return
      virtualizer.scrollToIndex(idx, { align: "start" })
      el.scrollTop -= SCROLL_MT
    }
    el.addEventListener("ogw:jump-turn", onJump)
    return () => el.removeEventListener("ogw:jump-turn", onJump)
  }, [scrollRef, virtualizer, turns.length])

  return (
    <div style={{ position: "relative", height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((vi) => (
        <div
          key={vi.key}
          data-index={vi.index}
          ref={virtualizer.measureElement}
          style={{
            position: "absolute",
            top: 0,
            left: 0,
            width: "100%",
            transform: `translateY(${vi.start}px)`,
          }}
        >
          {renderRow(turns[vi.index], vi.index)}
        </div>
      ))}
    </div>
  )
}
