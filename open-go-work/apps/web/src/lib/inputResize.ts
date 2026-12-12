/** 输入框拖高手柄的算术(纯函数,tests/inputResize.test.ts 直测)。
 *
 *  高度有两种状态:null = 跟着内容自动长高(默认);数字 = 手动基准高(内容少也保持,
 *  内容多继续长)。拖动只在一次手势内做增量:上拖变高、下拖收矮,拖到底(回到内容自然高)
 *  就恢复自动。 */
export const RESIZE_BASE_KEY = "ogw_input_base_h"
/** 位移过了这个数才算拖:轻点不该把输入框拖高几像素。 */
export const RESIZE_DRAG_THRESHOLD = 6
/** 手动高度上限:给消息区留地方。 */
const MAX_VIEWPORT_RATIO = 0.6
/** 轻点展开时的目标高:视口的这个比例。 */
const EXPANDED_VIEWPORT_RATIO = 0.4
/** 展开后至少比自然高多这么多,否则点了看不出变化。 */
const EXPANDED_MIN_EXTRA = 80

export interface ResizeStart {
  /** 拖动开始时的基准高 */
  h: number
  /** 收矮的下限:内容自然高 */
  min: number
}

export function resizeMax(viewportH: number): number {
  return Math.round(viewportH * MAX_VIEWPORT_RATIO)
}

/** 拖动位移 dy(上为正)之后的高度;回到自然高及以下返回 null(恢复自动)。 */
export function resizedHeight(start: ResizeStart, dy: number, viewportH: number): number | null {
  const next = start.h + dy
  if (next <= start.min) return null
  return Math.min(resizeMax(viewportH), Math.round(next))
}

/** 轻点药丸:已展开就收起(恢复自动);没展开就展开到上次记住的高度,没有记忆就按视口比例。 */
export function toggledHeight(
  current: number | null,
  natural: number,
  viewportH: number,
  remembered: number | null,
): number | null {
  if (current != null) return null
  const target = remembered != null && remembered > natural
    ? remembered
    : Math.max(natural + EXPANDED_MIN_EXTRA, Math.round(viewportH * EXPANDED_VIEWPORT_RATIO))
  return Math.min(resizeMax(viewportH), target)
}

/** localStorage 里的记忆值;没有或不是正数就是 null。 */
export function readRememberedHeight(raw: string | null): number | null {
  const n = Number(raw)
  return raw != null && Number.isFinite(n) && n > 0 ? n : null
}

/** 基准高落 localStorage:回到自动(拖到底/轻点收起/双击复位)必须清掉,
 *  否则下次打开页面又会自己展开到旧高度。 */
export function persistBaseHeight(h: number | null): void {
  try {
    if (h == null) localStorage.removeItem(RESIZE_BASE_KEY)
    else localStorage.setItem(RESIZE_BASE_KEY, String(h))
  } catch {
    /* 存不下就只在这一次生效 */
  }
}
