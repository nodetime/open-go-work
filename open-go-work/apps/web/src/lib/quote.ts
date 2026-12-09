/** 选中引用数据层纯函数(P0 起源,P1.5 扩展 HTML 三件套):发送时
 *  serializeQuotes 把引用块追加进用户文本(格式与附件注入同族,后端/微信
 *  链零改动);回显时 extractQuotes 反解出净正文与引用数组。五种 variant:
 *  lines(源码行段)/text(md 预览选中)/element(网页元素抓取)/note(元素
 *  注释,序列化时同 path 合并成一个注释块)/draw(页面圈选绘制)。
 *  另含 §2.3 选区坐标纯函数(parseDataLine/lineRange)。
 *  纪律:序列化与反解严格对称(往返不变式测试锁定);旧消息(无 variant)
 *  按 from 值回退 lines/text,P0 格式一字不动。 */

/** 保真上限:引用 text 超 2000 字符即截断,尾部加「…(截断)」,全文由 Read 指令兜底。 */
const TEXT_LIMIT = 2000
/** 网页元素 html 片段截断(element 专用,比 text 紧——样式摘要已在旁)。 */
const HTML_LIMIT = 1500

/** 截断兜底:超限截到 2000 字符并标注,微信端/历史消息只携带片段。 */
function clipText(text: string): string {
  return text.length > TEXT_LIMIT ? `${text.slice(0, TEXT_LIMIT)}…(截断)` : text
}

/** 圈选绘制形状(父层 SVG overlay 坐标,px,相对预览容器左上角)。 */
export interface DrawShape {
  kind: "rect" | "arrow" | "pen" | "ellipse" | "text"
  x: number
  y: number
  w?: number // rect/arrow/ellipse:宽(arrow 为 dx)
  h?: number // rect/arrow/ellipse:高(arrow 为 dy)
  points?: number[] // pen:扁平坐标 [x0,y0,x1,y1,…]
  label?: string // text:文字内容
  color?: string // 显示层笔色(不进序列化,CC 改样式不需要)
  sx?: number // 显示层:拖拽锚点十字(按下原点,矩形/圆归一化后 x/y 已非
  sy?: number // 起点故另存;不序列化,draft 期专用,commit 后无视觉)
}

/** 引用变体:判别字段,缺省按 from 回退(旧数据兼容)。 */
export type QuoteVariant = "lines" | "text" | "element" | "note" | "draw" | "file" | "dir"

/** 文件引用(原则一:圈划不转述;原则二:锚是语义坐标)。 */
export interface FileQuote {
  path: string // 相对项目根,如 "src/api/routes.py"
  from: number // lines: 起始行 1-based(含);其余 variant 恒 0
  to: number // lines: 结束行(含)
  text: string // lines/text:选中文本;element:html 片段;note:注释文字;draw:圈选说明
  variant?: QuoteVariant // 缺省: from > 0 ? "lines" : "text"
  cls?: string // element/note: 元素锚 'button.btn' 形态
  style?: string // element: computed 样式摘要
  shapes?: DrawShape[] // draw: 本次圈选的全部形状
}

/** 归一 variant(旧数据无字段时按 from 回退)。 */
function variantOf(q: FileQuote): QuoteVariant {
  if (q.variant != null) return q.variant
  return q.from > 0 ? "lines" : "text"
}

/** 发送序列化:引用块按传入序追加在用户文本之后;同 path 连续的 note
 *  聚簇合并成一个注释块(Orca annotation tray 同款:一批一送)。
 *  格式(CC 与微信两端都可读):
 *    (引用 src/api/routes.py 第 860-875 行,请用 Read 工具查看原文)
 *    > 选中第一行
 *  md 预览(无行号)头行降级「预览选中」;element/note/draw 见头行各自格式。 */
export function serializeQuotes(text: string, quotes: FileQuote[]): string {
  if (quotes.length === 0) return text
  const blocks: string[] = []
  let noteBuf: FileQuote[] = []
  let drawBuf: FileQuote[] = []
  const flushNotes = () => {
    if (noteBuf.length === 0) return
    const p = noteBuf[0].path
    const body = noteBuf
      .map((n, i) => `> ${i + 1}① <${n.cls ?? n.path}>: ${clipText(n.text)}`)
      .join("\n")
    blocks.push(`(注释 ${p} 共 ${noteBuf.length} 条)\n${body}`)
    noteBuf = []
  }
  const shapeLine = (s: DrawShape): string => {
    if (s.kind === "pen") return `手绘(${Math.round(s.x)},${Math.round(s.y)},${(s.points ?? []).length} 点)`
    if (s.kind === "ellipse") return `圆(左 ${Math.round(s.x)},上 ${Math.round(s.y)},宽 ${Math.round(s.w ?? 0)},高 ${Math.round(s.h ?? 0)})`
    if (s.kind === "text") return `文字(${Math.round(s.x)},${Math.round(s.y)}):${s.label ?? ""}`
    if (s.kind === "arrow") return `箭头(${Math.round(s.x)},${Math.round(s.y)} → ${Math.round(s.x + (s.w ?? 0))},${Math.round(s.y + (s.h ?? 0))})`
    return `矩形(左 ${Math.round(s.x)},上 ${Math.round(s.y)},宽 ${Math.round(s.w ?? 0)},高 ${Math.round(s.h ?? 0)})`
  }
  const flushDraw = () => {
    if (drawBuf.length === 0) return
    const p = drawBuf[0].path
    const n = drawBuf.reduce((a, q) => a + (q.shapes?.length ?? 0), 0)
    const body = drawBuf
      .flatMap((q) => [
        ...(q.shapes ?? []).map((s) => `> ${shapeLine(s)}`),
        ...(q.text ? [`> 说明: ${clipText(q.text)}`] : []),
      ])
      .join("\n")
    blocks.push(`(圈选 ${p} 页面区域 ${n} 处)\n${body}`)
    drawBuf = []
  }
  for (const q of quotes) {
    const v = variantOf(q)
    if (v === "note") {
      // 聚簇:不同 path 的注释各自成块
      if (noteBuf.length > 0 && noteBuf[0].path !== q.path) flushNotes()
      noteBuf.push(q)
      continue
    }
    if (v === "draw") {
      if (drawBuf.length > 0 && drawBuf[0].path !== q.path) flushDraw()
      drawBuf.push(q)
      continue
    }
    flushNotes()
    flushDraw()
    if (v === "lines") {
      const body = clipText(q.text).split("\n").map((l) => `> ${l}`).join("\n")
      blocks.push(`(引用 ${q.path} 第 ${q.from}-${q.to} 行,请用 Read 工具查看原文)\n${body}`)
    } else if (v === "file") {
      // 整文件引用(项目空间拖入):只有 path,无行段无引文——CC 自己 Read
      blocks.push(`(引用 ${q.path} 整个文件,请用 Read 工具查看原文)`)
    } else if (v === "dir") {
      // 目录引用(项目空间拖入):Read 读不了目录,指 LS 浏览、按需 Read
      blocks.push(`(引用 ${q.path} 目录,请用 LS/Glob 工具浏览其中文件再按需 Read)`)
    } else if (v === "text") {
      const body = clipText(q.text).split("\n").map((l) => `> ${l}`).join("\n")
      blocks.push(`(引用 ${q.path} 预览选中,请用 Read 工具查看原文)\n${body}`)
    } else if (v === "element") {
      const html = q.text.length > HTML_LIMIT ? `${q.text.slice(0, HTML_LIMIT)}…(截断)` : q.text
      const body = html.split("\n").map((l) => `> ${l}`).join("\n")
      blocks.push(
        `(引用 ${q.path} 网页元素 <${q.cls ?? "?"}>,请按片段与样式修改)\n${body}\n> 样式: ${q.style ?? ""}`,
      )
    }
  }
  flushNotes()
  flushDraw()
  const appended = blocks.join("\n\n")
  return text.length > 0 ? `${text}\n${appended}` : appended
}

/** 反解正则(与 serializeQuotes 严格对称,往返不变式即证明)。
 *  内容行取 + 不取 *——只认「块头后紧跟 > 行」的完整形态:
 *  正文里单独一行括号注记(后面没有 > 行)不匹配,嵌套误伤面收窄到零。 */
const LINES_RE = /\(引用 ([^)]+?) 第 (\d+)-(\d+) 行,请用 Read 工具查看原文\)\n((?:> .*(?:\n|$))+)/g
const FILE_RE = /\(引用 ([^)]+?) 整个文件,请用 Read 工具查看原文\)/g
const DIR_RE = /\(引用 ([^)]+?) 目录,请用 LS\/Glob 工具浏览其中文件再按需 Read\)/g
const TEXT_RE = /\(引用 ([^)]+?) 预览选中,请用 Read 工具查看原文\)\n((?:> .*(?:\n|$))+)/g
const ELEMENT_RE = /\(引用 ([^)]+?) 网页元素 <([^>]*)>,请按片段与样式修改\)\n((?:> .*(?:\n|$))+)/g
const NOTE_RE = /\(注释 ([^)]+?) 共 (\d+) 条\)\n((?:> .*(?:\n|$))+)/g
const DRAW_RE = /\(圈选 ([^)]+?) 页面区域 (\d+) 处\)\n((?:> .*(?:\n|$))+)/g

/** > 行块 → 原文行(剥 "> " 前缀,保内部空行)。 */
const unquote = (body: string): string =>
  body.replace(/\n$/, "").split("\n").map((l) => l.slice(2)).join("\n")

/** 回显反解:从历史/回显 prompt 中剥出全部引用块;匹配顺序即发送序。
 *  note 块拆回多条;draw 只回文本层(shapes 坐标不还原——回显只画 chip,
 *  编号标记/重放属于发送前预览的事,不在历史消息职责内)。 */
export function extractQuotes(prompt: string): { clean: string; quotes: FileQuote[] } {
  const quotes: FileQuote[] = []
  // 链式剥:每步在前一步输出上跑(input 显式传,不闭包捕获外层 prompt——
  // 否则后一步把前一步剥过的结果原样带回来)
  const strip = (
    input: string,
    re: RegExp,
    toQ: (m: RegExpExecArray) => FileQuote | FileQuote[],
  ): string => {
    let out = ""
    let last = 0
    re.lastIndex = 0
    let m: RegExpExecArray | null
    while ((m = re.exec(input)) != null) {
      const one = toQ(m)
      quotes.push(...(Array.isArray(one) ? one : [one]))
      out += input.slice(last, m.index)
      last = m.index + m[0].length
    }
    return out + input.slice(last)
  }
  let s = prompt
  // 旧格式(lines/text)不写 variant 字段:variantOf 按 from 回退,P0 深等测试保持
  s = strip(s, LINES_RE, (m) => ({ path: m[1], from: Number(m[2]), to: Number(m[3]), text: unquote(m[4]) }))
  s = strip(s, FILE_RE, (m) => ({ path: m[1], from: 0, to: 0, text: "", variant: "file" as const }))
  s = strip(s, DIR_RE, (m) => ({ path: m[1], from: 0, to: 0, text: "", variant: "dir" as const }))
  s = strip(s, TEXT_RE, (m) => ({ path: m[1], from: 0, to: 0, text: unquote(m[2]) }))
  s = strip(s, ELEMENT_RE, (m) => {
    const raw = unquote(m[3])
    // 样式行是块内最后一个「> 样式: 」前缀行,归 style;其余归 html
    const lines = raw.split("\n")
    const si = lines.findIndex((l) => l.startsWith("样式: "))
    const html = (si >= 0 ? lines.slice(0, si) : lines).join("\n")
    const style = si >= 0 ? lines[si].slice(4) : ""
    return { path: m[1], from: 0, to: 0, text: html, cls: m[2], style, variant: "element" as const }
  })
  s = strip(s, NOTE_RE, (m) =>
    unquote(m[3]).split("\n").map((l) => {
      // 行形「① <cls>: 文字」;拆不出锚的整行当文字
      const mm = /^\d+① <(.+?)>: ?(.*)$/.exec(l)
      return mm
        ? { path: m[1], from: 0, to: 0, text: mm[2], cls: mm[1], variant: "note" as const }
        : { path: m[1], from: 0, to: 0, text: l, variant: "note" as const }
    }),
  )
  s = strip(s, DRAW_RE, (m) => {
    // 每坐标行开一条,「说明: 」行并入前一条(与序列化逐条两行对称)
    const out: FileQuote[] = []
    for (const l of unquote(m[3]).split("\n")) {
      if (l.startsWith("说明: ")) {
        if (out.length > 0) out[out.length - 1].text = l.slice(4)
      } else {
        out.push({ path: m[1], from: 0, to: 0, text: l, variant: "draw" as const })
      }
    }
    return out
  })
  if (quotes.length === 0) return { clean: prompt, quotes }
  return { clean: s.trimEnd(), quotes }
}

/** md 预览选中(渲染 DOM 无行号)的降级格式:from=to=0 标记预览态。 */
export function mdQuote(path: string, selText: string): FileQuote {
  // 不写 variant:与旧格式反解对称(from=0 由 variantOf 回退 text),P0 深等保持
  return { path, from: 0, to: 0, text: selText }
}

/** 网页元素抓取(HtmlAnnotate grab 模式产出)。 */
export function elementQuote(path: string, cls: string, html: string, style: string): FileQuote {
  return { path, from: 0, to: 0, text: html, cls, style, variant: "element" }
}

/** 元素注释(note 模式产出,托盘攒批发)。 */
export function noteQuote(path: string, cls: string, note: string): FileQuote {
  return { path, from: 0, to: 0, text: note, cls, variant: "note" }
}

/** 页面圈选(draw 模式产出,shapes 随会话叠加)。 */
export function drawQuote(path: string, shapes: DrawShape[], note: string): FileQuote {
  return { path, from: 0, to: 0, text: note, shapes, variant: "draw" }
}

/** chip 短显(原则五:文件名优先,全路径放 title 里):
 *  lines "routes.py:860-875" / text "notes.md·选中段" / element "a.html·元素"
 *  / note "a.html·注释" / draw "a.html·圈选";单行引用收敛 "routes.py:860"。 */
export function quoteLabel(q: FileQuote): string {
  const name = q.path.split("/").pop() || q.path
  const v = variantOf(q)
  if (v === "text") return `${name}·选中段`
  if (v === "element") return `${name}·元素`
  if (v === "note") return `${name}·注释`
  if (v === "draw") return `${name}·圈选`
  if (v === "file") return name
  if (v === "dir") return `${name}/`
  return q.from === q.to ? `${name}:${q.from}` : `${name}:${q.from}-${q.to}`
}

/** chip 图标(QuoteChip 按 variant 选)。 */
export function quoteIcon(q: FileQuote): string {
  const v = variantOf(q)
  if (v === "element") return "🧲"
  if (v === "note") return "📝"
  if (v === "draw") return "✏️"
  if (v === "file") return "📎"
  if (v === "dir") return "📁"
  return "📄"
}

/** chip title 的来源说明(小白体验:title 增强产物)。 */
export function quoteSource(q: FileQuote): string {
  const v = variantOf(q)
  if (v === "text") return "预览中选中的文字段落"
  if (v === "element") return `网页元素 <${q.cls ?? "?"}>`
  if (v === "note") return `元素 <${q.cls ?? "?"}> 上的注释`
  if (v === "draw") return `页面圈选 ${q.shapes?.length ?? 0} 处`
  if (v === "file") return "从项目空间拖入的文件引用"
  if (v === "dir") return "从项目空间拖入的目录引用(LS 浏览)"
  return `源码第 ${q.from}-${q.to} 行`
}

/** data-line 属性解析(§2.3 纯函数层):合法 1-based 正整数行号才认;
 *  null/空串/0/非数字一律 null——md 态渲染 DOM 与异常属性走同一条降级路。 */
export function parseDataLine(v: string | null): number | null {
  if (v == null || !/^\d+$/.test(v)) return null
  const n = Number(v)
  return n >= 1 ? n : null
}

/** 两端行号合并成行段(§2.3 纯函数层):拖选方向无关,取 min/max;
 *  任一端无行号(选在行号列外/渲染 DOM 无 data-line)返回 null。 */
export function lineRange(
  a: number | null,
  b: number | null,
): { from: number; to: number } | null {
  if (a == null || b == null) return null
  return { from: Math.min(a, b), to: Math.max(a, b) }
}
