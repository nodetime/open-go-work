/** HTML 预览三件套容器:抓取/注释/绘制(2026-12-06,Orca「Annotate 箭头菜单」
 *  移植,spec docs/specs/2026-12-06-html-annotate-spec.md)。
 *
 *  结构:iframe(沙箱,注入只读 inspect 桥)+ 父层 SVG 绘制 overlay + 可拖动
 *  浮动工具条(六点手柄,仿 Orca 实拍:深色胶囊、激活态高亮、拖到哪停哪)。
 *  - 抓取(grab):iframe 内 hover 高亮+元素信息条(tag "文本" WxH),click →
 *    elementQuote(html+computed 摘要)入输入卡引用队列(ogw:quote-add)
 *  - 注释(note):同款选中,click 后父层行内输入框写注释 → noteQuote 攒批
 *  - 绘制(draw):overlay 接管指针画矩形/箭头/手绘(红 #E5484D),松手配一句
 *    说明(可空)→ drawQuote;发送时同 path 聚簇成「(圈选 … N 处)」一块
 *  沙箱边界不变:allow-scripts 不给 same-origin,桥脚本只读 DOM 零写;
 *  父监听 message 按 ev.source === iframe.contentWindow 过滤。 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as RPointerEvent,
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
type DrawTool = "rect" | "arrow" | "pen"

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
  children: React.ReactNode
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

/** 单个形状的 SVG 渲染(红 #E5484D,仿用户实拍圈选笔触)。 */
function ShapeView({ s }: { s: DrawShape }) {
  const C = "#E5484D"
  if (s.kind === "rect")
    return <rect x={s.x} y={s.y} width={s.w ?? 0} height={s.h ?? 0} rx={4} fill="none" stroke={C} strokeWidth={2.5} />
  if (s.kind === "pen")
    return (
      <polyline
        points={(s.points ?? []).filter((_, i) => i < 400).map((n, i) => (i % 2 === 0 ? `${n},${(s.points ?? [])[i + 1] ?? n}` : "")).filter(Boolean).join(" ")}
        fill="none" stroke={C} strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round"
      />
    )
  // arrow:主线 + 三角头(按方向自动)
  const x2 = s.x + (s.w ?? 0), y2 = s.y + (s.h ?? 0)
  const ang = Math.atan2(s.h ?? 0, s.w ?? 0), L = 12
  return (
    <g stroke={C} strokeWidth={2.5} fill="none" strokeLinecap="round">
      <line x1={s.x} y1={s.y} x2={x2} y2={y2} />
      <line x1={x2} y1={y2} x2={x2 - L * Math.cos(ang - Math.PI / 7)} y2={y2 - L * Math.sin(ang - Math.PI / 7)} />
      <line x1={x2} y1={y2} x2={x2 - L * Math.cos(ang + Math.PI / 7)} y2={y2 - L * Math.sin(ang + Math.PI / 7)} />
    </g>
  )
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
  const [shapes, setShapes] = useState<DrawShape[]>([])
  const [draft, setDraft] = useState<DrawShape | null>(null)
  const [noteAt, setNoteAt] = useState<{ x: number; y: number; cls: string } | null>(null)
  const [drawDone, setDrawDone] = useState<DrawShape | null>(null)
  const [drawNoteAt, setDrawNoteAt] = useState<{ x: number; y: number } | null>(null)
  const [lastGrab, setLastGrab] = useState<FileQuote | null>(null)
  const [bar, setBar] = useState<{ x: number; y: number } | null>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const dragBar = useRef<{ x: number; y: number } | null>(null)
  const drawStart = useRef<{ x: number; y: number } | null>(null)
  const [copied, setCopied] = useState(false)

  // 模式下发到 iframe 桥(grab/note 开拾取);iframe onload 后补发一次
  // (桥脚本可能晚于父侧 postMessage 就绪)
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
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  function onBarMove(e: RPointerEvent<HTMLSpanElement>) {
    const d = dragBar.current
    const wrap = wrapRef.current?.getBoundingClientRect()
    if (d == null || wrap == null) return
    // 夹在容器内(留把手余量,拖不丢)
    setBar({
      x: Math.min(Math.max(e.clientX - d.x - wrap.left, 4), Math.max(wrap.width - 80, 4)),
      y: Math.min(Math.max(e.clientY - d.y - wrap.top, 4), Math.max(wrap.height - 40, 4)),
    })
  }
  function onBarUp() {
    dragBar.current = null
  }

  // 绘制 overlay 指针三段
  function onDrawDown(e: RPointerEvent<SVGSVGElement>) {
    if (mode !== "draw" || e.button !== 0) return
    const r = e.currentTarget.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    drawStart.current = { x, y }
    setDraft(drawTool === "pen" ? { kind: "pen", x, y, points: [x, y] } : { kind: drawTool, x, y, w: 0, h: 0 })
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  function onDrawMove(e: RPointerEvent<SVGSVGElement>) {
    if (drawStart.current == null || draft == null) return
    const r = e.currentTarget.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    if (draft.kind === "pen") {
      setDraft({ ...draft, points: [...(draft.points ?? []).slice(-400), x, y] })
    } else {
      const s = drawStart.current
      setDraft({ ...draft, x: Math.min(s.x, x), y: Math.min(s.y, y), w: Math.abs(x - s.x), h: Math.abs(y - s.y) })
    }
  }
  function onDrawUp() {
    if (draft == null) return
    const tiny = draft.kind === "pen" ? (draft.points ?? []).length < 4 : (draft.w ?? 0) < 6 && (draft.h ?? 0) < 6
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

  function pickMode(m: Mode) {
    setMode((cur) => (cur === m ? "browse" : m))
    setNoteAt(null)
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
        {shapes.map((s, i) => <ShapeView key={i} s={s} />)}
        {draft != null && <ShapeView s={draft} />}
      </svg>

      {/* 可拖动浮动工具条(六点手柄,默认底部居中;拖到哪停哪) */}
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
          onPointerUp={onBarUp}
        >
          ⠿
        </span>
        <ToolBtn active={mode === "grab"} onClick={() => pickMode("grab")} title="单击页面元素,抓 HTML+样式引用到输入框">
          🎯 抓取
        </ToolBtn>
        <ToolBtn active={mode === "note"} onClick={() => pickMode("note")} title="点元素写注释,攒批随消息发">
          📝 注释
        </ToolBtn>
        <ToolBtn active={drawing} onClick={() => pickMode("draw")} title="在页面上画矩形/箭头/手绘圈出问题">
          ✏️ 绘制
        </ToolBtn>
        {drawing && (
          <span className="ml-0.5 flex items-center gap-0.5 rounded-full border border-white/25 p-0.5">
            {([["rect", "▭"], ["arrow", "➚"], ["pen", "✎"]] as const).map(([t, ic]) => (
              <button
                key={t}
                type="button"
                title={t === "rect" ? "矩形" : t === "arrow" ? "箭头" : "手绘"}
                onClick={() => setDrawTool(t)}
                className={cn(
                  "rounded-full px-2 py-1 leading-none transition-colors",
                  drawTool === t ? "bg-white/90 text-neutral-900" : "text-white/75 hover:bg-white/10",
                )}
              >
                {ic}
              </button>
            ))}
          </span>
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
          title="收起工具条(清除本页圈选痕迹)"
          onClick={() => {
            setMode("browse")
            setShapes([])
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
            setShapes((ss) => [...ss, drawDone])
            window.dispatchEvent(new CustomEvent("ogw:quote-add", { detail: drawQuote(path, [drawDone], v) }))
            setDrawDone(null)
            setDrawNoteAt(null)
          }}
          onCancel={() => {
            setDrawDone(null)
            setDrawNoteAt(null)
          }}
        />
      )}
    </div>
  )
}
