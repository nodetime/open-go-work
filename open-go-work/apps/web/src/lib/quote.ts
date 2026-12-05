/** 选中引用数据层纯函数(P0-3,与 attach.ts 同族):发送时 serializeQuotes
 *  把引用块追加进用户文本(格式与附件注入同族,后端/微信链零改动);回显时
 *  extractQuotes 反解出净正文与引用数组(与 stripAttachInjection 同分工);
 *  mdQuote 服务预览态降级,quoteLabel 服务 chip 短显(文件名优先)。
 *  另含 §2.3 选区坐标纯函数(parseDataLine/lineRange):data-line 解析与
 *  行段合并不碰 DOM,DOM 胶水(anchorNode/focusNode → closest)留在
 *  pages/files/shared.tsx——纯函数落 .ts 才能被 node --test 直测。 */

/** 保真上限:引用 text 超 2000 字符即截断,尾部加「…(截断)」,全文由 Read 指令兜底。 */
const TEXT_LIMIT = 2000

/** 截断兜底:超限截到 2000 字符并标注,微信端/历史消息只携带片段。 */
function clipText(text: string): string {
  return text.length > TEXT_LIMIT ? `${text.slice(0, TEXT_LIMIT)}…(截断)` : text
}

/** 文件引用(原则一:圈划不转述;原则二:锚是行号语义坐标)。 */
export interface FileQuote {
  path: string // 相对项目根,如 "src/api/routes.py"
  from: number // 起始行 1-based(含)
  to: number // 结束行(含);md 预览选中无行号时 from=to=0
  text: string // 选中原文字符,发送前截断 2000 字符(保真上限)
}

/** 发送序列化:引用块按选中时间序追加在用户文本之后,块间空行分隔。格式:
 *    (引用 src/api/routes.py 第 860-875 行,请用 Read 工具查看原文)
 *    > 选中第一行
 *    > 选中第二行
 *  md 预览选中(无行号)头行降级为「(引用 {path} 预览选中,请用 Read 工具查看原文)」。 */
export function serializeQuotes(text: string, quotes: FileQuote[]): string {
  if (quotes.length === 0) return text
  const blocks = quotes.map((q) => {
    const head =
      q.from === 0 && q.to === 0
        ? `(引用 ${q.path} 预览选中,请用 Read 工具查看原文)`
        : `(引用 ${q.path} 第 ${q.from}-${q.to} 行,请用 Read 工具查看原文)`
    const body = clipText(q.text)
      .split("\n")
      .map((l) => `> ${l}`)
      .join("\n")
    return `${head}\n${body}`
  })
  const appended = blocks.join("\n\n")
  return text.length > 0 ? `${text}\n${appended}` : appended
}

/** 反解正则(与 serializeQuotes 严格对称,往返不变式即证明)。
 *  内容行取 + 不取 *——只认「块头后紧跟 > 行」的完整形态:
 *  正文里单独一行括号注记(后面没有 > 行)不匹配,嵌套误伤面收窄到零。 */
const QUOTE_RE =
  /\(引用 ([^)]+?) (?:第 (\d+)-(\d+) 行|预览选中),请用 Read 工具查看原文\)\n((?:> .*(?:\n|$))+)/g

/** 回显反解:从历史/回显 prompt 中剥出引用块;匹配顺序即选中时间序。 */
export function extractQuotes(prompt: string): { clean: string; quotes: FileQuote[] } {
  const quotes: FileQuote[] = []
  const stripped = prompt.replace(
    QUOTE_RE,
    (_m: string, path: string, from: string | undefined, to: string | undefined, body: string) => {
      quotes.push({
        path,
        from: from === undefined ? 0 : Number(from),
        to: to === undefined ? 0 : Number(to),
        text: body.replace(/\n$/, "").split("\n").map((l) => l.slice(2)).join("\n"),
      })
      return ""
    },
  )
  // 无引用原样返回(普通消息零开销);剥过块则收掉尾部残余换行
  if (quotes.length === 0) return { clean: prompt, quotes }
  return { clean: stripped.trimEnd(), quotes }
}

/** md 预览选中(渲染 DOM 无行号)的降级格式:from=to=0 标记预览态。 */
export function mdQuote(path: string, selText: string): FileQuote {
  return { path, from: 0, to: 0, text: selText }
}

/** chip 短显:"routes.py:860-875"(原则五:文件名优先,全路径放 title 里);
 *  预览态短显 "notes.md·选中段"(小白体验整改:「(预览)」普通人看不懂,
 *  12-05 实弹走查确认),单行引用收敛为 "routes.py:860"。 */
export function quoteLabel(q: FileQuote): string {
  const name = q.path.split("/").pop() || q.path
  if (q.from === 0 && q.to === 0) return `${name}·选中段`
  return q.from === q.to ? `${name}:${q.from}` : `${name}:${q.from}-${q.to}`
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
