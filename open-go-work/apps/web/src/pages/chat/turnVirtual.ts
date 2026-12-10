/** 消息流虚拟化的纯逻辑(node --test 可测,无 alias/组件依赖):
 *  启用阈值、稳定键、首测高度启发式。组件壳在 VirtualTurns.tsx。 */
import type { Turn } from "../../lib/turns"

/** 低于该轮数不做虚拟化:全渲染无感,行为与历史版本完全一致 */
export const VIRTUALIZE_MIN = 60

/** 虚拟行的稳定键:会话前缀 + 轮键(role+turnNo),跨会话不撞缓存;
 * turnNo 缺失(进行中的临时块)退 index 键,稳定性随数组尾部追加保持 */
export function turnItemKey(t: Turn, i: number, keyPrefix: string): string {
  return t.turnNo != null ? `${keyPrefix}:${t.role[0]}${t.turnNo}` : `${keyPrefix}:i${i}`
}

/** 首测高度启发式:按文本长度线性起步再 clamp——只影响挂载前的
 * totalSize 预估(滚动条长度/首屏 range),挂载后 ResizeObserver 实测修正 */
export function estimateTurnSize(t: Turn): number {
  const len = (t.text ?? "").length
  return Math.round(Math.min(1600, Math.max(88, 88 + len * 0.35)))
}
