/** 首页目录行的实时状态徽标:6px 圆点 + 文案(数字等宽),desktop/mobile 同一个。
 *  dot 为 null(数据没回来 / 该行本来就没有状态)时整个不渲染——位置留空,不出「…」或假数据。 */
import type { HubDot } from "@/lib/hubStatus"

export function HubDotBadge({ dot }: { dot: HubDot | null }) {
  if (dot == null) return null
  return (
    <span className="flex shrink-0 items-center gap-1.5 text-xs tabular-nums text-muted-foreground">
      <span className="size-1.5 rounded-full" style={{ background: dot.dot }} />
      {dot.text}
    </span>
  )
}
