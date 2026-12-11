/** 消息目录轨:贴消息区右缘,一条人类消息一根刻度。

 *  对标 Orca 的 native-chat rail(github.com/stablyai/orca,MIT);调研与设计见
 *  deliver/2026-11-27-message-rail-design.md。
 *  - 平时 40% 淡显;悬停、键盘聚焦、预览卡打开、对话滚动时点亮,停手后淡回
 *  - 当前读到的那根(或悬停的那根)更长更实;超过 20 条均匀抽样,首尾与当前必留
 *  - 点一下:该消息滚到容器顶沿,对应刻度立刻点亮,滚动停稳前不被改写
 *  - 悬停/键盘聚焦出预览卡(人类消息 2 行 + AI 回复 3 行)
 *  - 整条轨一个 Tab 焦点;上下键逐条(含没画出来的),Home/End 跳首尾,
 *    Enter 跳转,Esc 取消
 *  - 滚轮放在轨上照常滚动对话;触屏不弹预览;消息区窄于 512px 不显示
 *  纯逻辑(抽样/预览/当前条)在 ./messageRail.ts,有单测。 */
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
  type WheelEvent as ReactWheelEvent,
} from "react"
import type { Turn } from "@/lib/turns"
import { cn } from "@/lib/utils"
import { buildRailItems, findActiveTick, sampleTicks, type RailItem } from "./messageRail"

/** 消息区窄于这个宽度不显示:预览卡会盖住正文 */
const MIN_WIDTH_PX = 512
/** 滚动停稳多久后重算当前条(滚动中不算,免得刻度闪烁) */
const SETTLE_MS = 120
/** 滚动点亮轨道,停手多久后淡回 */
const AWAKE_MS = 300
/** 指针离开轨道/预览卡多久后收卡(留出移到卡上的时间) */
const HIDE_DELAY_MS = 100
/** 点击刻度后这么久还没发生滚动,就认为已在目标位置,解除「停稳前不改写」 */
const NO_SCROLL_MS = 200
/** 让预览卡第一行与刻度对齐:卡片内边距 16 + 半行 */
const PREVIEW_FIRST_LINE_PX = 24
/** 预览卡高度上限的估计值,用来不让它越出容器底沿 */
const PREVIEW_MAX_HEIGHT_PX = 150

function railLabel(item: RailItem): string {
  return item.text || (item.hasAttachments ? "附件" : "消息")
}

export function MessageRail({
  turns,
  scrollRef,
}: {
  turns: readonly Turn[]
  scrollRef: RefObject<HTMLDivElement | null>
}) {
  const items = useMemo(() => buildRailItems(turns), [turns])
  // 用消息对象本身(而非序号)记住「哪一条」:向上加载更早消息时序号整体后移,
  // 而对象引用不变。找不到(整表被替换,如切会话)就当作没有,稍后按位置重算。
  const at = (turn: Turn | null): number | null => {
    if (!turn) return null
    const i = items.findIndex((item) => item.turn === turn)
    return i >= 0 ? i : null
  }
  const [activeTurn, setActiveTurn] = useState<Turn | null>(null)
  const [hoverTurn, setHoverTurn] = useState<Turn | null>(null)
  const [kbdTurn, setKbdTurn] = useState<Turn | null>(null)
  const active = at(activeTurn)
  const hovered = at(hoverTurn)
  const kbd = at(kbdTurn)

  const [wide, setWide] = useState(true)
  /** 滚动条占掉的宽度:轨道贴在滚动条内侧,不压在滚动条上 */
  const [gutter, setGutter] = useState(0)
  const [awake, setAwake] = useState(false)
  const [previewTop, setPreviewTop] = useState(8)
  const railRef = useRef<HTMLDivElement | null>(null)
  /** 点击刻度后的第一次「滚动停稳」不改写当前条:落点在底部附近时滚不到顶沿,
   *  按位置重算会跳到别的刻度 */
  const latched = useRef(false)
  const scrolledSinceJump = useRef(false)
  const settleTimer = useRef(0)
  const awakeTimer = useRef(0)
  const hideTimer = useRef(0)

  const bubbleOf = (idx: number): HTMLElement | null =>
    scrollRef.current?.querySelector<HTMLElement>(`[data-turn-idx="${idx}"]`) ?? null

  /** 当前条 = 视口顶端所在的那条人类消息;滚到底取最后一条 */
  const readActive = () => {
    const el = scrollRef.current
    if (!el) return
    const base = el.getBoundingClientRect().top
    const tops = items.map((item) => {
      const node = bubbleOf(item.idx)
      return node ? node.getBoundingClientRect().top - base : Number.POSITIVE_INFINITY
    })
    const i = findActiveTick(tops, el)
    setActiveTurn(i == null ? null : (items[i]?.turn ?? null))
  }

  // 对话滚动:点亮轨道;停稳后重算当前条。与 useChat 的 handleScroll(加载更早/
  // 新消息气泡)并存——那是 React 的 onScroll,这里是独立监听,互不影响。
  // 依赖 items 与容器:消息表变了才重新订阅。
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onScroll = () => {
      scrolledSinceJump.current = true
      setAwake(true)
      window.clearTimeout(awakeTimer.current)
      awakeTimer.current = window.setTimeout(() => setAwake(false), AWAKE_MS)
      window.clearTimeout(settleTimer.current)
      settleTimer.current = window.setTimeout(() => {
        if (latched.current) {
          latched.current = false
          return
        }
        readActive()
      }, SETTLE_MS)
    }
    // 消息表变了就按位置重读一次;点击后的滚动途中不读(落点由「停稳」那一步定)
    if (!latched.current) readActive()
    el.addEventListener("scroll", onScroll, { passive: true })
    return () => {
      el.removeEventListener("scroll", onScroll)
      window.clearTimeout(settleTimer.current)
      window.clearTimeout(awakeTimer.current)
    }
    // readActive 是闭包,随渲染更新;真正决定订阅的只有 items 和容器
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [items, scrollRef])

  // 宽度与滚动条宽度:变窄到盖住正文就隐藏
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const measure = () => {
      setWide(el.clientWidth >= MIN_WIDTH_PX)
      setGutter(el.offsetWidth - el.clientWidth)
    }
    measure()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [scrollRef])

  useEffect(
    () => () => {
      window.clearTimeout(settleTimer.current)
      window.clearTimeout(awakeTimer.current)
      window.clearTimeout(hideTimer.current)
    },
    [],
  )

  const cancelHide = () => window.clearTimeout(hideTimer.current)
  const scheduleHide = () => {
    cancelHide()
    hideTimer.current = window.setTimeout(() => setHoverTurn(null), HIDE_DELAY_MS)
  }

  /** 跳到第 i 条:消息滚到容器顶沿,刻度立刻点亮 */
  const jump = (i: number) => {
    const target = items[i]
    const node = target ? bubbleOf(target.idx) : null
    if (!target || !node) return
    cancelHide()
    setHoverTurn(null)
    setActiveTurn(target.turn)
    latched.current = true
    scrolledSinceJump.current = false
    window.setTimeout(() => {
      if (!scrolledSinceJump.current) latched.current = false
    }, NO_SCROLL_MS)
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    // 长会话虚拟化下未挂载的行没有 DOM:node 落空时广播跳转事件,
    // VirtualTurns 用 scrollToIndex 接住(短会话全渲染永远有 node,不走这)
    if (node) {
      node.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" })
    } else {
      scrollRef.current?.dispatchEvent(
        new CustomEvent("ogw:jump-turn", { detail: { index: target.idx } }),
      )
    }
  }

  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const cur = kbd ?? active ?? 0
    let next: number | null = null
    switch (e.key) {
      case "ArrowDown":
        next = Math.min(items.length - 1, cur + 1)
        break
      case "ArrowUp":
        next = Math.max(0, cur - 1)
        break
      case "Home":
        next = 0
        break
      case "End":
        next = items.length - 1
        break
      case "Enter":
      case " ":
        jump(cur)
        break
      case "Escape":
        setKbdTurn(null)
        break
      default:
        return
    }
    e.preventDefault()
    if (next !== null) setKbdTurn(items[next]?.turn ?? null)
  }

  /** 滚轮落在轨上:转给对话容器(轨在滚动容器外,浏览器不会自己滚) */
  const onWheel = (e: ReactWheelEvent<HTMLDivElement>) => {
    const el = scrollRef.current
    if (e.ctrlKey || !el) return // Ctrl+滚轮是页面缩放,不接管
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? el.clientHeight : 1
    el.scrollTop += e.deltaY * unit
  }

  const previewIdx = hovered ?? kbd
  // 预览卡贴着对应刻度:第一行与刻度对齐,且不越出容器底沿(渲染前量好,不闪)
  useLayoutEffect(() => {
    if (previewIdx == null) return
    const tick = railRef.current?.querySelector<HTMLElement>(`[data-turn-tick="${previewIdx}"]`)
    const wrap = railRef.current?.parentElement
    if (!tick || !wrap) return
    const top =
      tick.getBoundingClientRect().top +
      tick.offsetHeight / 2 -
      wrap.getBoundingClientRect().top -
      PREVIEW_FIRST_LINE_PX
    setPreviewTop(Math.max(8, Math.min(top, wrap.clientHeight - PREVIEW_MAX_HEIGHT_PX)))
  }, [previewIdx])

  const ticks = useMemo(
    () => sampleTicks(items.length, [active, hovered, kbd].filter((i): i is number => i != null)),
    [items.length, active, hovered, kbd],
  )

  if (!wide || items.length === 0) return null
  const preview = previewIdx != null ? items[previewIdx] : undefined
  const lit = awake || hovered != null || kbd != null

  return (
    <>
      <div
        ref={railRef}
        role="toolbar"
        aria-orientation="vertical"
        aria-label="你的消息"
        tabIndex={0}
        data-turn-rail=""
        data-lit={lit ? "" : undefined}
        style={{ right: gutter + 10 }}
        className={cn(
          "absolute top-1/2 z-10 flex w-6 -translate-y-1/2 flex-col rounded-xl",
          "opacity-40 transition-opacity delay-700 duration-500 ease-out motion-reduce:transition-none",
          "hover:opacity-100 hover:delay-0 hover:duration-150",
          "focus-visible:opacity-100 focus-visible:delay-0 focus-visible:duration-150 focus-visible:outline-none",
          "data-lit:opacity-100 data-lit:delay-0 data-lit:duration-150",
        )}
        onPointerLeave={scheduleHide}
        onFocus={(e) => {
          // 键盘进来才有「聚焦条」;鼠标点刻度也会聚焦,但不该弹预览
          if (e.currentTarget.matches(":focus-visible")) {
            setKbdTurn((k) => k ?? activeTurn ?? items[0]?.turn ?? null)
          }
        }}
        onBlur={(e) => {
          if (e.currentTarget.contains(e.relatedTarget as Node | null)) return
          setKbdTurn(null)
          cancelHide()
          setHoverTurn(null)
        }}
        onKeyDown={onKeyDown}
        onWheel={onWheel}
      >
        {ticks.map((i) => {
          const item = items[i]
          if (!item) return null
          // 预览优先:悬停/键盘聚焦哪条,哪条点亮
          const on = previewIdx != null ? i === previewIdx : i === active
          return (
            <button
              key={item.idx}
              type="button"
              tabIndex={-1}
              data-turn-tick={i}
              aria-label={`第 ${i + 1} 条,共 ${items.length} 条:${railLabel(item)}`}
              aria-current={i === active ? "true" : undefined}
              className={cn(
                "flex w-full shrink-0 cursor-pointer items-center justify-center rounded-sm py-1 focus-visible:outline-none",
                kbd === i && "ring-2 ring-primary/60",
              )}
              onPointerEnter={(e: ReactPointerEvent<HTMLButtonElement>) => {
                if (e.pointerType === "touch") return
                cancelHide()
                setHoverTurn(item.turn)
              }}
              onClick={() => jump(i)}
            >
              <span
                aria-hidden
                className={cn(
                  "block h-[3px] rounded-full transition-[width,background-color] duration-150 motion-reduce:transition-none",
                  on ? "w-5 bg-foreground" : "w-3 bg-foreground/50",
                )}
              />
            </button>
          )
        })}
      </div>
      {preview && (
        <div
          role="tooltip"
          style={{ top: previewTop, right: gutter + 42 }}
          className="absolute z-20 w-72 rounded-lg border border-border bg-popover p-4 text-popover-foreground shadow-md"
          onPointerEnter={cancelHide}
          onPointerLeave={scheduleHide}
        >
          <p className="line-clamp-2 text-xs leading-snug">{railLabel(preview)}</p>
          {preview.reply && (
            <p className="mt-1 line-clamp-3 text-xs leading-snug text-muted-foreground">
              {preview.reply}
            </p>
          )}
        </div>
      )}
    </>
  )
}
