/** 选中引用浮层(P0-2,详细设计 §3;Orca「Add to chat」同款心智):
 *  包住文件预览正文做选区检测——桌面 onMouseUp 即时出浮层,移动端长按选词走
 *  document selectionchange 稳定 300ms 出浮层;定位贴选区上缘居中,贴顶翻到
 *  下缘(fixed + 视口坐标,不做滚动跟随,滚动即收防漂移)。点击「引用到
 *  输入框」广播 ogw:quote-add(useChat 攒批;原则三:插入不发送)并清空
 *  选区。消失条件:选区清空 / 点击别处 / Esc / 滚动;编辑态(调用方 textarea
 *  分支不渲染本组件)与 diff 态(enabled=false)不出现,选区 <1 字符不出现。
 *  行段计算由调用方注入(files/shared 的 selectionLines,避免组件层反向依赖
 *  页面层):返回 null(md 预览态渲染 DOM 无 data-line)走 mdQuote 降级,
 *  浮层小字标注「文件名·选中段」。 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEventHandler,
  type ReactNode,
} from "react"
import { mdQuote, quoteLabel, type FileQuote } from "@/lib/quote"

/** 浮层态:选区矩形换算出的落点 + 预览用引用(换文件/关开关由
 *  useEffect [path, enabled] 直接收浮层,不必存快照)。 */
interface QuoteTip {
  x: number // 选区水平中心(视口坐标)
  y: number // 贴上缘 = rect.top / 翻下缘 = rect.bottom
  below: boolean // true = 浮层挂选区下缘(选区贴顶时)
  quote: FileQuote
}

/** 选区贴顶阈值:选区上缘不足这个高度(浮层高 + 间距 + 余量)就翻到下缘。 */
const FLIP_BELOW_TOP = 72
/** selectionchange 稳定窗:300ms 内选区不再变化才出浮层(移动端长按选词与
 *  触摸滚动的区分,§7 边界行)。 */
const SETTLE_MS = 300
/** 浮层与选区缘的间距(px)。 */
const TIP_GAP = 8

/** 节点是否落在预览容器内(文本节点取宿主元素):选区任一端在容器外
 *  (页面其他区域/浮层自身的选择)不接管。 */
function nodeInRoot(node: Node | null, root: HTMLElement): boolean {
  const el = node instanceof Element ? node : (node?.parentElement ?? null)
  return el != null && root.contains(el)
}

export function QuotePopover({
  path,
  enabled,
  linesOf,
  children,
}: {
  /** 当前预览文件路径(引用的来源坐标) */
  path: string
  /** 浮层开关:diff 态 / html 沙箱态为 false(编辑态不渲染本组件,天然禁) */
  enabled: boolean
  /** 选区 → 行段(files/shared 的 selectionLines 注入;null = md 降级) */
  linesOf: (root: HTMLElement) => { from: number; to: number } | null
  children: ReactNode
}) {
  const rootRef = useRef<HTMLDivElement>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  const settleTimer = useRef<number | undefined>(undefined)
  const [tip, setTip] = useState<QuoteTip | null>(null)

  /** 从当前选区出浮层(mouseup 与 selectionchange 稳定共用;不合条件即收)。 */
  const show = useCallback(() => {
    const root = rootRef.current
    const sel = window.getSelection()
    if (!enabled || root == null || sel == null || sel.rangeCount === 0 || sel.isCollapsed) {
      setTip(null)
      return
    }
    const selText = sel.toString()
    // 选区 <1 字符、或锚点/焦点任一落在预览容器外,不出现
    if (!selText || !nodeInRoot(sel.anchorNode, root) || !nodeInRoot(sel.focusNode, root)) {
      setTip(null)
      return
    }
    // 源码态带行段;md 预览态渲染 DOM 无 data-line → mdQuote 降级(§3)
    const lines = linesOf(root)
    const quote = lines
      ? { path, from: lines.from, to: lines.to, text: selText }
      : mdQuote(path, selText)
    // 贴选区上缘居中;选区贴顶翻到下缘(浮层别顶出视口)
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    const below = rect.top < FLIP_BELOW_TOP
    setTip({ x: rect.left + rect.width / 2, y: below ? rect.bottom : rect.top, below, quote })
  }, [enabled, linesOf, path])

  // 换文件 / 关浮层开关:旧浮层引用的是旧文件,立即收
  useEffect(() => {
    setTip(null)
  }, [path, enabled])

  // 选区变化:清空/折叠立即收浮层;新选区进 300ms 稳定窗(移动端出浮层的
  // 主通道;桌面 mouseup 即时出,稳定窗到点再幂等刷一次,双通道无冲突)
  useEffect(() => {
    const onSelChange = () => {
      window.clearTimeout(settleTimer.current)
      const sel = window.getSelection()
      if (sel == null || sel.isCollapsed || !sel.toString()) {
        setTip(null)
        return
      }
      settleTimer.current = window.setTimeout(show, SETTLE_MS)
    }
    document.addEventListener("selectionchange", onSelChange)
    return () => {
      document.removeEventListener("selectionchange", onSelChange)
      window.clearTimeout(settleTimer.current)
    }
  }, [show])

  // 点击别处收浮层(点浮层自身不收,交给按钮 click);捕获段先于拖动起手
  useEffect(() => {
    const onDown = (ev: PointerEvent) => {
      const el = tipRef.current
      if (el != null && !el.contains(ev.target as Node)) setTip(null)
    }
    document.addEventListener("pointerdown", onDown, true)
    return () => document.removeEventListener("pointerdown", onDown, true)
  }, [])

  // Esc 收浮层
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setTip(null)
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [])

  // 滚动即收(捕获段吃预览容器内所有滚动源):浮层 fixed 不随内容走,
  // 滚动后不收会漂移到错误位置
  useEffect(() => {
    const root = rootRef.current
    if (root == null) return
    const onScroll = () => setTip(null)
    root.addEventListener("scroll", onScroll, true)
    return () => root.removeEventListener("scroll", onScroll, true)
  }, [])

  /** 引用到输入框:广播 FileQuote 给 useChat 攒批,清空选区即收浮层。 */
  function addQuote() {
    if (tip == null) return
    window.dispatchEvent(new CustomEvent<FileQuote>("ogw:quote-add", { detail: tip.quote }))
    window.getSelection()?.removeAllRanges() // 清空选区(selectionchange 同步收浮层)
    setTip(null)
  }

  const onMouseUp: MouseEventHandler<HTMLDivElement> | undefined = enabled ? show : undefined

  return (
    <div
      ref={rootRef}
      onMouseUp={onMouseUp}
      className="relative flex min-h-0 flex-1 flex-col"
    >
      {children}
      {tip != null && (
        <div
          ref={tipRef}
          className="animate-pop fixed z-50 flex flex-col items-center gap-0.5 rounded-md border border-border bg-card px-2.5 py-1.5 shadow-lg"
          style={{
            left: tip.x,
            top: tip.y,
            transform: tip.below
              ? `translate(-50%, ${TIP_GAP}px)`
              : `translate(-50%, calc(-100% - ${TIP_GAP}px))`,
          }}
        >
          <button className="whitespace-nowrap text-xs font-medium text-foreground" onClick={addQuote}>
            📄 引用到输入框
          </button>
          {/* 小字预览:源码态 quoteLabel(文件名:行段);md 降级标「选中文字段落」
 *          (小白体验整改:原「预览选中(无行号)」普通人看不懂,12-05 实弹) */}
          <span
            className="max-w-56 truncate font-mono text-[10px] text-muted-foreground"
            title={tip.quote.path}
          >
            {tip.quote.from === 0 && tip.quote.to === 0
              ? `${tip.quote.path.split("/").pop() ?? tip.quote.path}·选中段`
              : quoteLabel(tip.quote)}
          </span>
        </div>
      )}
    </div>
  )
}
