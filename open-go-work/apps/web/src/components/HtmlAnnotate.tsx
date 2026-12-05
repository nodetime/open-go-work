/** HTML 预览三件套容器:抓取/注释/绘制(2026-12-06,Orca「Annotate 箭头菜单」
 *  移植,spec docs/specs/2026-12-06-html-annotate-spec.md;绘制 v2 当日重做——
 *  照 Orca 实拍补齐子工具全量:画笔/箭头/矩形/圆形/文字/颜色选择/撤销/重做/
 *  垃圾桶删除,单行胶囊内嵌展开不换行)。
 *
 *  结构:iframe(沙箱,注入只读 inspect 桥)+ 父层 SVG 绘制 overlay + 可拖动
 *  浮动工具条(六点手柄)。
 *  - 抓取(grab):iframe 内 hover 高亮+元素信息条(tag "文本" WxH),click →
 *    elementQuote(html+computed 摘要)入输入卡引用队列(ogw:quote-add)
 *  - 注释(note):同款选中,click 后父层行内输入框写注释 → noteQuote 攒批
 *  - 绘制(draw):五笔型(笔/箭头/矩形/圆/文字)+五色笔;撤销/重做双向同步
 *    输入卡 chips(ogw:quote-remove / ogw:quote-clear);垃圾桶清本页全部
 *  沙箱边界不变:allow-scripts 不给 same-origin,桥脚本只读 DOM 零写;
 *  父监听 message 按 ev.source === iframe.contentWindow 过滤。 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as RPointerEvent,
  type ReactNode,
} from "react"
import { cn } from "@/lib/utils"
import {
  drawQuote,
  elementQuote,
  noteQuote,
  type DrawShape,
  type FileQuote,
} from "@/lib/quote"

type Mode = "browse" | "grab" | "note" | "draw"
type DrawTool = "pen" | "arrow" | "rect" | "ellipse" | "text"

/** 笔色板(标注五色;color 是显示层信息,不进序列化)。 */
const COLORS = [
  { name: "红", hex: "#E5484D" },
  { name: "黄", hex: "#F5A524" },
  { name: "绿", hex: "#30A46C" },
  { name: "蓝", hex: "#0091FF" },
  { name: "黑", hex: "#1D1D1D" },
]

/** 桥脚本(注入 iframe head):拾取开关经 postMessage 下发;hover 高亮+
 *  信息条;click 抓元素外发。只读 DOM,零写(除高亮 outline 与信息条样式)。 */
const BRIDGE = `<script>(function(){
var on=false,cur=null;
window.addEventListener('message',function(ev){var d=ev.data||{};if(d.type==='ogw-mode'){on=!!d.on;if(!on){unhl();info(null)}}});
function info(t){var b=document.getElementById('__ogw_info');if(!t){if(b)b.remove();return}
if(!b){b=document.createElement('div');b.id='__ogw_info';b.style.cssText='position:fixed;left:8px;bottom:8px;z-index:2147483647;background:#1f2421;color:#fff;font:11px/1.5 ui-monospace,monospace;padding:4px 10px;border-radius:999px;pointer-events:none;max-width:80%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';(document.body||document.documentElement).appendChild(b)}
b.textContent=t}
function unhl(){if(cur){cur.style.outline='';cur=null}}
document.addEventListener('mouseover',function(e){if(!on)return;e.preventDefault();unhl();cur=e.target;cur.style.outline='2px solid #4A7A1E';
var r=cur.getBoundingClientRect(),cn=cur.className&&cur.className.toString?cur.className.toString().trim().split(/\\s+/).slice(0,2).join('.'):'';
info(cur.tagName.toLowerCase()+(cn?'.'+cn:'')+' "'+(cur.textContent||'').replace(/\\s+/g,' ').trim().slice(0,40)+'" '+Math.round(r.width)+'x'+Math.round(r.height))},true);
document.addEventListener('mouseout',function(e){if(on&&e.target===cur)unhl()},true);
var KEYS=['color','background-color','font-size','font-weight','padding','margin','border','border-radius'];
document.addEventListener('click',function(e){if(!on)return;e.preventDefault();e.stopPropagation();
var t=e.target;if(t===document.documentElement&&t.children.length===1&&t.children[0].tagName==='BODY')t=t.children[0];
var r=t.getBoundingClientRect(),cs=getComputedStyle(t),cn=t.className&&t.className.toString?t.className.toString().trim().split(/\\s+/).slice(0,2).join('.'):'';
parent.postMessage({type:'ogw-inspect',cls:t.tagName.toLowerCase()+(cn?'.'+cn:''),text:(t.textContent||'').replace(/\\s+/g,' ').trim().slice(0,80),html:t.outerHTML.slice(0,1500),rect:{x:r.left,y:r.top,w:r.width,h:r.height},style:KEYS.map(function(k){return k+':'+cs.getPropertyValue(k)}).join(';')},'*')},true);
})();<\/script>`

/** 有 <head> 插 head 首,有 <html> 插 html 首,裸片段前拼。 */
function injectBridge(content: string): string {
  if (/<head[^>]*>/i.test(content)) return content.replace(/<head[^>]*>/i, (m) => m + BRIDGE)
  if (/<html[^>]*>/i.test(content)) return content.replace(/<html[^>]*>/i, (m) => m + BRIDGE)
  return BRIDGE + content
}

/** 桥外发的元素信息(load 时父侧的类型契约)。 */
interface InspectMsg {
  type: "ogw-inspect"
  cls: string
  text: string
  html: string
  rect: { x: number; y: number; w: number; h: number }
  style: string
}

/** 深色工具条按钮(Orca 实拍形态:图标+中文,激活态实底胶囊)。 */
function ToolBtn({
  active,
  onClick,
  title,
  children,
  disabled,
}: {
  active?: boolean
  onClick: () => void
  title: string
  children: ReactNode
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex items-center gap-1 rounded-full px-2.5 py-1.5 transition-colors",
        active ? "bg-[#7CB342] font-medium text-white" : "text-white/80 hover:bg-white/10 hover:text-white",
        disabled && "cursor-not-allowed opacity-35 hover:bg-transparent",
      )}
    >
      {children}
    </button>
  )
}

/** 图标型子工具(无文字,触控目标收紧;激活白底反色——Orca 同款突出)。 */
function IconBtn({
  active,
  onClick,
  title,
  children,
  disabled,
}: {
  active?: boolean
  onClick: () => void
  title: string
  children: ReactNode
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex size-8 items-center justify-center rounded-full text-[15px] leading-none transition-colors",
        active ? "bg-white/90 text-neutral-900" : "text-white/75 hover:bg-white/10 hover:text-white",
        disabled && "cursor-not-allowed opacity-30 hover:bg-transparent",
      )}
    >
      {children}
    </button>
  )
}

/** 行内说明输入(note/draw 共用):fixed 小输入框,Enter 提交/Esc 取消。 */
function InlineInput({
  at,
  placeholder,
  onCommit,
  onCancel,
}: {
  at: { x: number; y: number }
  placeholder: string
  onCommit: (v: string) => void
  onCancel: () => void
}) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => ref.current?.focus(), [])
  return (
    <input
      ref={ref}
      placeholder={placeholder}
      className="fixed z-50 w-56 rounded-md border border-[#7CB342]/60 bg-card px-2 py-1.5 text-[13px] shadow-xl outline-none"
      style={{ left: at.x, top: at.y }}
      onKeyDown={(e) => {
        if (e.key === "Enter") onCommit(ref.current?.value.trim() ?? "")
        if (e.key === "Escape") onCancel()
        e.stopPropagation()
      }}
      onBlur={() => onCommit(ref.current?.value.trim() ?? "")}
    />
  )
}

/** 单个形状的 SVG 渲染(按 shape 自带笔色,缺省红;文字白描边增可读)。 */
function ShapeView({ s }: { s: DrawShape }) {
  const C = s.color ?? "#E5484D"
  if (s.kind === "rect")
    return <rect x={s.x} y={s.y} width={s.w ?? 0} height={s.h ?? 0} rx={4} fill="none" stroke={C} strokeWidth={2.5} />
  if (s.kind === "ellipse")
    return (
      <ellipse
        cx={s.x + (s.w ?? 0) / 2}
        cy={s.y + (s.h ?? 0) / 2}
        rx={(s.w ?? 0) / 2}
        ry={(s.h ?? 0) / 2}
        fill="none"
        stroke={C}
        strokeWidth={2.5}
      />
    )
  if (s.kind === "text")
    return (
      <text
        x={s.x}
        y={s.y}
        fontSize={16}
        fontWeight={700}
        fill={C}
        stroke="#fff"
        strokeWidth={3}
        paintOrder="stroke"
        style={{ pointerEvents: "none" }}
      >
        {s.label ?? ""}
      </text>
    )
  if (s.kind === "pen")
    return (
      <polyline
        points={(s.points ?? [])
          .filter((_, i) => i % 2 === 0)
          .map((x, i) => `${x},${(s.points ?? [])[i * 2 + 1] ?? x}`)
          .join(" ")}
        fill="none"
        stroke={C}
        strokeWidth={2.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    )
  // arrow:主线 + 两撇头(角度=atan2 带符号差值,方向严格跟手;头长随线长
  // 自适应——短线头不比线长,长线头不细弱)
  const x2 = s.x + (s.w ?? 0), y2 = s.y + (s.h ?? 0)
  const ang = Math.atan2(s.h ?? 0, s.w ?? 0)
  const L = Math.min(14, Math.max(7, Math.hypot(s.w ?? 0, s.h ?? 0) * 0.25))
  return (
    <g stroke={C} strokeWidth={2.5} fill="none" strokeLinecap="round">
      <line x1={s.x} y1={s.y} x2={x2} y2={y2} />
      <line x1={x2} y1={y2} x2={x2 - L * Math.cos(ang - Math.PI / 7)} y2={y2 - L * Math.sin(ang - Math.PI / 7)} />
      <line x1={x2} y1={y2} x2={x2 - L * Math.cos(ang + Math.PI / 7)} y2={y2 - L * Math.sin(ang + Math.PI / 7)} />
    </g>
  )
}

/** 撤销栈条目:shape+它的说明(重做时原样回放,包括发回输入卡的 note)。 */
interface Stroke {
  shape: DrawShape
  note: string
}

export function HtmlAnnotate({
  path,
  content,
  className,
}: {
  path: string
  content: string
  className?: string
}) {
  const [mode, setMode] = useState<Mode>("browse")
  const [drawTool, setDrawTool] = useState<DrawTool>("rect")
  const [color, setColor] = useState(COLORS[0].hex)
  const [colorOpen, setColorOpen] = useState(false)
  const [shapes, setShapes] = useState<Stroke[]>([])
  const [redo, setRedo] = useState<Stroke[]>([])
  const [draft, setDraft] = useState<DrawShape | null>(null)
  const [noteAt, setNoteAt] = useState<{ x: number; y: number; cls: string } | null>(null)
  const [drawDone, setDrawDone] = useState<DrawShape | null>(null)
  const [drawNoteAt, setDrawNoteAt] = useState<{ x: number; y: number } | null>(null)
  const [textAt, setTextAt] = useState<{ x: number; y: number } | null>(null)
  const [lastGrab, setLastGrab] = useState<FileQuote | null>(null)
  const [bar, setBar] = useState<{ x: number; y: number } | null>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const dragBar = useRef<{ x: number; y: number } | null>(null)
  const drawStart = useRef<{ x: number; y: number } | null>(null)
  const [copied, setCopied] = useState(false)

  // 模式下发到 iframe 桥(grab/note 开拾取);iframe onload 后补发一次
  const postMode = useCallback(() => {
    iframeRef.current?.contentWindow?.postMessage(
      { type: "ogw-mode", on: mode === "grab" || mode === "note" },
      "*",
    )
  }, [mode])
  useEffect(postMode, [postMode])

  // 桥外发:抓元素 → grab 直接入引用队列;note 开行内输入
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      const win = iframeRef.current?.contentWindow
      if (win == null || ev.source !== win) return
      const d = ev.data as InspectMsg | undefined
      if (d?.type !== "ogw-inspect") return
      const q = elementQuote(path, d.cls, d.html, d.style)
      setLastGrab(q)
      if (mode === "grab") {
        window.dispatchEvent(new CustomEvent("ogw:quote-add", { detail: q }))
      } else if (mode === "note") {
        // 元素左上角(视口系)定位行内输入框
        const r = iframeRef.current?.getBoundingClientRect()
        if (r != null) setNoteAt({ x: r.left + d.rect.x, y: r.top + d.rect.y + 4, cls: d.cls })
      }
    }
    window.addEventListener("message", onMsg)
    return () => window.removeEventListener("message", onMsg)
  }, [mode, path])

  // 工具条拖动:手柄 down 记指针相对工具条左上的偏移 + 以当前实际位置为起点
  function onBarDown(e: RPointerEvent<HTMLSpanElement>) {
    const wrap = wrapRef.current?.getBoundingClientRect()
    const bar0 = (e.currentTarget.closest("div[data-ogw-bar]") as HTMLElement)?.getBoundingClientRect()
    if (wrap == null || bar0 == null) return
    dragBar.current = { x: e.clientX - bar0.left, y: e.clientY - bar0.top }
    setBar({ x: bar0.left - wrap.left, y: bar0.top - wrap.top })
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {
      // 合成事件(自动化)无真实指针映射,capture 失败不致命:move/up 仍冒泡到容器
    }
  }
  function onBarMove(e: RPointerEvent<HTMLSpanElement>) {
    const d = dragBar.current
    const wrap = wrapRef.current?.getBoundingClientRect()
    if (d == null || wrap == null) return
    setBar({
      x: Math.min(Math.max(e.clientX - d.x - wrap.left, 4), Math.max(wrap.width - 80, 4)),
      y: Math.min(Math.max(e.clientY - d.y - wrap.top, 4), Math.max(wrap.height - 40, 4)),
    })
  }

  /** 一笔完成:页面上冻结 + 发回输入卡;清重做栈(编辑器标准语义)。 */
  const commit = useCallback(
    (shape: DrawShape, note: string) => {
      setShapes((ss) => [...ss, { shape, note }])
      setRedo([])
      window.dispatchEvent(
        new CustomEvent("ogw:quote-add", { detail: drawQuote(path, [shape], note) }),
      )
    },
    [path],
  )

  // 绘制 overlay 指针三段(text 工具走点击弹输入,不拖拽)
  function onDrawDown(e: RPointerEvent<SVGSVGElement>) {
    if (mode !== "draw" || e.button !== 0) return
    const r = e.currentTarget.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    if (drawTool === "text") {
      const wr = wrapRef.current?.getBoundingClientRect()
      if (wr != null) setTextAt({ x: wr.left + x, y: wr.top + y - 10 })
      return
    }
    drawStart.current = { x, y }
    setDraft(
      drawTool === "pen"
        ? { kind: "pen", x, y, points: [x, y], color }
        : { kind: drawTool, x, y, w: 0, h: 0, color, sx: x, sy: y },
    )
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {
      // 同上:合成事件容错
    }
  }
  function onDrawMove(e: RPointerEvent<SVGSVGElement>) {
    if (drawStart.current == null || draft == null) return
    const r = e.currentTarget.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    if (draft.kind === "pen") {
      setDraft({ ...draft, points: [...(draft.points ?? []).slice(-400), x, y] })
    } else if (draft.kind === "arrow") {
      // 箭头保持拖拽方向:按下=尾,当前=头(不归一化——向左/向上拖时翻转成
      // 左上出发就是「起点落点奇怪」的根因;atan2 用带符号差值头自动朝对)
      const s = drawStart.current
      setDraft({ ...draft, w: x - s.x, h: y - s.y })
    } else {
      // 矩形/圆:任意方向拖拽都归一成正框(与 Orca 同款无方向语义)
      const s = drawStart.current
      setDraft({ ...draft, x: Math.min(s.x, x), y: Math.min(s.y, y), w: Math.abs(x - s.x), h: Math.abs(y - s.y) })
    }
  }
  function onDrawUp() {
    if (draft == null) return
    // 误触判定取绝对值:箭头 w/h 带方向符号(向左/向上为负),不 abs 时
    // 负方向箭头恒被判 tiny 丢弃(画了就消失)——用户实报「方向性是绝对的」
    const tiny =
      draft.kind === "pen"
        ? (draft.points ?? []).length < 4
        : Math.abs(draft.w ?? 0) < 6 && Math.abs(draft.h ?? 0) < 6
    drawStart.current = null
    if (tiny) {
      setDraft(null) // 误触/单击:丢弃
      return
    }
    setDrawDone(draft)
    setDraft(null)
    const r = wrapRef.current?.getBoundingClientRect()
    setDrawNoteAt(r != null ? { x: r.left + draft.x + 8, y: r.top + draft.y + 8 } : { x: 200, y: 200 })
  }

  /** 撤销:页面 pop 尾笔 → 通知输入卡移除该 path 最后一条圈选。 */
  function undo() {
    setShapes((ss) => {
      if (ss.length === 0) return ss
      const last = ss[ss.length - 1]
      setRedo((rr) => [...rr, last])
      window.dispatchEvent(new CustomEvent("ogw:quote-remove", { detail: { path, variant: "draw" } }))
      return ss.slice(0, -1)
    })
  }
  /** 重做:重放尾笔(含原说明)回页面与输入卡。 */
  function redoOne() {
    setRedo((rr) => {
      if (rr.length === 0) return rr
      const last = rr[rr.length - 1]
      setShapes((ss) => [...ss, last])
      window.dispatchEvent(
        new CustomEvent("ogw:quote-add", { detail: drawQuote(path, [last.shape], last.note) }),
      )
      return rr.slice(0, -1)
    })
  }
  /** 垃圾桶:清本页全部笔划与输入卡上该 path 的全部圈选。 */
  function clearAll() {
    if (shapes.length === 0 && redo.length === 0) return
    setShapes([])
    setRedo([])
    window.dispatchEvent(new CustomEvent("ogw:quote-clear", { detail: { path, variant: "draw" } }))
  }

  function pickMode(m: Mode) {
    setMode((cur) => (cur === m ? "browse" : m))
    setNoteAt(null)
    setColorOpen(false)
  }

  const drawing = mode === "draw"

  return (
    <div ref={wrapRef} className={cn("relative flex min-h-0 flex-1 flex-col", className)}>
      <iframe
        ref={iframeRef}
        title={path}
        srcDoc={injectBridge(content)}
        sandbox="allow-scripts allow-popups"
        className="min-h-0 w-full flex-1 border-0 bg-white"
        onLoad={postMode}
      />
      {/* 绘制 overlay:仅 draw 模式接管指针;已冻结 shapes 常显(浏览模式也可见) */}
      <svg
        className="absolute inset-0 z-10 h-full w-full"
        style={{ pointerEvents: drawing ? "auto" : "none" }}
        onPointerDown={onDrawDown}
        onPointerMove={onDrawMove}
        onPointerUp={onDrawUp}
      >
        {shapes.map((s, i) => <ShapeView key={i} s={s.shape} />)}
        {draft != null && <ShapeView s={draft} />}
        {/* 拖拽中:按下原点画十字准星(Orca 同款——向左/向上拖时矩形/圆的
            x/y 已被归一化,真实起点在 sx/sy;松手 commit 后十字消失只留形状) */}
        {draft?.sx != null && draft.sy != null && (
          <g stroke={draft.color ?? "#E5484D"} strokeWidth={1.5} pointerEvents="none">
            <line x1={draft.sx - 7} y1={draft.sy} x2={draft.sx + 7} y2={draft.sy} />
            <line x1={draft.sx} y1={draft.sy - 7} x2={draft.sx} y2={draft.sy + 7} />
          </g>
        )}
      </svg>

      {/* 可拖动浮动工具条(六点手柄,默认底部居中;拖到哪停哪)。
          绘制激活时中段内嵌展开子工具(Orca 同款单行不换行)。 */}
      <div
        data-ogw-bar=""
        className="absolute z-20 flex select-none items-center gap-0.5 rounded-full bg-neutral-900/95 p-1 text-[12px] text-white shadow-xl backdrop-blur"
        style={
          bar != null
            ? { left: bar.x, top: bar.y }
            : { left: "50%", bottom: 14, transform: "translateX(-50%)" }
        }
      >
        <span
          title="拖动工具条到顺手的位置"
          className="cursor-grab touch-none rounded-full px-1.5 py-1.5 leading-none text-white/60 hover:text-white active:cursor-grabbing"
          onPointerDown={onBarDown}
          onPointerMove={onBarMove}
          onPointerUp={() => (dragBar.current = null)}
        >
          ⠿
        </span>
        <ToolBtn active={mode === "grab"} onClick={() => pickMode("grab")} title="单击页面元素,抓 HTML+样式引用到输入框">
          🎯 抓取
        </ToolBtn>
        <ToolBtn active={mode === "note"} onClick={() => pickMode("note")} title="点元素写注释,攒批随消息发">
          📝 注释
        </ToolBtn>
        <ToolBtn active={drawing} onClick={() => pickMode("draw")} title="在页面上画标注圈出问题">
          ✏️ 绘制
        </ToolBtn>
        {drawing && (
          <>
            <span className="mx-0.5 h-5 w-px shrink-0 bg-white/20" />
            <span className="flex items-center gap-0.5">
              <IconBtn active={drawTool === "pen"} onClick={() => setDrawTool("pen")} title="画笔(自由手绘)">
                ✎
              </IconBtn>
              <IconBtn active={drawTool === "arrow"} onClick={() => setDrawTool("arrow")} title="箭头">
                ➚
              </IconBtn>
              <IconBtn active={drawTool === "rect"} onClick={() => setDrawTool("rect")} title="矩形">
                ▭
              </IconBtn>
              <IconBtn active={drawTool === "ellipse"} onClick={() => setDrawTool("ellipse")} title="圆形/椭圆">
                ◯
              </IconBtn>
              <IconBtn active={drawTool === "text"} onClick={() => setDrawTool("text")} title="文字(点页面位置输入)">
                T
              </IconBtn>
            </span>
            {/* 颜色选择:当前色圆点,点开五色迷你板 */}
            <span className="relative flex items-center">
              <button
                type="button"
                title={`笔色:${COLORS.find((c) => c.hex === color)?.name ?? ""}(点开换色)`}
                onClick={() => setColorOpen((v) => !v)}
                className="mx-1 size-5 rounded-full border-2 border-white/70 transition-transform hover:scale-110"
                style={{ background: color }}
              />
              {colorOpen && (
                <span className="absolute left-1/2 top-full z-30 mt-1.5 flex -translate-x-1/2 items-center gap-1 rounded-full bg-neutral-900/95 p-1 shadow-xl">
                  {COLORS.map((c) => (
                    <button
                      key={c.hex}
                      type="button"
                      title={c.name}
                      onClick={() => {
                        setColor(c.hex)
                        setColorOpen(false)
                      }}
                      className={cn(
                        "size-5 rounded-full border transition-transform hover:scale-110",
                        color === c.hex ? "border-white" : "border-white/40",
                      )}
                      style={{ background: c.hex }}
                    />
                  ))}
                </span>
              )}
            </span>
            <span className="mx-0.5 h-5 w-px shrink-0 bg-white/20" />
            <IconBtn onClick={undo} title="撤销上一笔" disabled={shapes.length === 0}>
              ↶
            </IconBtn>
            <IconBtn onClick={redoOne} title="重做" disabled={redo.length === 0}>
              ↷
            </IconBtn>
            <IconBtn onClick={clearAll} title="清空本页全部标注" disabled={shapes.length === 0 && redo.length === 0}>
              🗑
            </IconBtn>
          </>
        )}
        <span className="mx-0.5 h-4 w-px bg-white/20" />
        <ToolBtn
          disabled={lastGrab == null}
          onClick={() => {
            if (lastGrab != null) {
              void navigator.clipboard.writeText(lastGrab.text).then(
                () => {
                  setCopied(true)
                  window.setTimeout(() => setCopied(false), 1500)
                },
                () => setCopied(false),
              )
            }
          }}
          title={lastGrab == null ? "先抓取一个元素" : "复制最近抓取的 HTML 片段"}
        >
          {copied ? "已复制" : "⧉ 复制"}
        </ToolBtn>
        <button
          type="button"
          title="收起工具条(清除本页标注痕迹)"
          onClick={() => {
            setMode("browse")
            clearAll()
          }}
          className="rounded-full px-2 py-1.5 text-white/60 transition-colors hover:bg-white/10 hover:text-white"
        >
          ✕
        </button>
      </div>

      {/* note 行内输入 */}
      {noteAt != null && (
        <InlineInput
          at={noteAt}
          placeholder={`注释 <${noteAt.cls}>:这里要改成…`}
          onCommit={(v) => {
            if (v) window.dispatchEvent(new CustomEvent("ogw:quote-add", { detail: noteQuote(path, noteAt.cls, v) }))
            setNoteAt(null)
          }}
          onCancel={() => setNoteAt(null)}
        />
      )}
      {/* draw 说明输入(可空提交) */}
      {drawNoteAt != null && drawDone != null && (
        <InlineInput
          at={drawNoteAt}
          placeholder="这处圈选的问题是…(可空)"
          onCommit={(v) => {
            commit(drawDone, v)
            setDrawDone(null)
            setDrawNoteAt(null)
          }}
          onCancel={() => {
            setDrawDone(null)
            setDrawNoteAt(null)
          }}
        />
      )}
      {/* 文字工具输入:内容即标注 */}
      {textAt != null && (
        <InlineInput
          at={textAt}
          placeholder="要写在页面上的文字…"
          onCommit={(v) => {
            if (v) commit({ kind: "text", x: textAt.x - (wrapRef.current?.getBoundingClientRect().left ?? 0), y: textAt.y - (wrapRef.current?.getBoundingClientRect().top ?? 0) + 10, label: v, color }, "")
            setTextAt(null)
          }}
          onCancel={() => setTextAt(null)}
        />
      )}
    </div>
  )
}
