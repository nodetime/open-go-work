/** 统一 Markdown 渲染(2026-12-04 方案 A,streamdown)。
 *
 * 品牌定调「nodetime-paper」(22:30 拍板,美观第一/引包≠放弃自研审美):
 * Orca 的黑底是它深色终端血统的默认,我们不跟——本站设计语言是
 * 柠檬绿×纸白(白瓷底 #FBFEFC/柠檬奶油 #F0FAD7/橄榄墨绿 #22371A 仅
 * 作左栏锚)。代码块因此走纸面浅色:底 #F7FBEF(比 muted 亮半档),
 * 着色橄榄绿系自研 shiki 主题(关键字/字符串/注释同族不同色)。
 * 容器层再压掉 streamdown 蹭来的 bg-sidebar 深色,头部条同步纸色。
 *
 * 引擎在独立包 @streamdown/code(依赖 shiki),不装则永远 fallback
 * 未着色(22:15 实弹踩过)。远程图片纪律:不自动加载(防 IP 泄露)。
 *
 * file:line 链接化(P0-4,§5.1):渲染前对 text 过 linkifyFileLine(纯
 * 正则,流式每帧重跑);#ogw-open: 假协议链接渲染成 button,点击广播
 * ogw:open-file 事件(监听接线在 chat Desktop/Mobile)——Md 同时被
 * assistant 消息与 md 预览共用,两处链接点击都走同一事件桥。
 */
import { code as codeEngine } from "@streamdown/code"
import { Streamdown, type ThemeInput } from "streamdown"
import type { ReactNode } from "react"
import { linkifyFileLine } from "@/lib/fileLine"

const noRemoteImages = {
  img: ({ alt }: { alt?: string }) => (
    <span className="mx-0.5 rounded bg-muted px-1 py-0.5 text-[11px] text-muted-foreground">
      🖼 {alt || "图片"}(未自动加载)
    </span>
  ),
}

/** #ogw-open:path:line 点击(§5.1 事件桥发射方):decode 后按最后一个冒号
 *  拆行号,广播 ogw:open-file {path, line};拆不出行号(防御)按无行号打开,
 *  落地端只开文件不高亮。 */
function openFileLine(s: string) {
  const m = /^(.*):(\d+)$/.exec(s)
  window.dispatchEvent(
    new CustomEvent("ogw:open-file", {
      detail: m == null ? { path: s } : { path: m[1], line: Number(m[2]) },
    }),
  )
}

/** Streamdown 组件覆盖(在 noRemoteImages 基础上增自定义 a):#ogw-open:
 *  开头的 href 是链接化产物,渲染成 button 点击走事件桥(不开导航、不动
 *  地址栏);其余链接原样 <a>,远程图片纪律照旧。 */
const mdComponents = {
  ...noRemoteImages,
  a: ({ href, children }: { href?: string; children?: ReactNode }) =>
    href != null && href.startsWith("#ogw-open:") ? (
      <button
        type="button"
        title="打开文件并定位到该行"
        onClick={() => openFileLine(decodeURIComponent(href.slice("#ogw-open:".length)))}
        className="font-mono text-primary underline decoration-primary/40 underline-offset-2 transition-colors hover:decoration-primary"
      >
        {children}
      </button>
    ) : (
      <a href={href}>{children}</a>
    ),
}

/** 品牌代码主题:柠檬绿纸面系(textmate 规则,shiki ThemeRegistration)。 */
const paperTheme = {
  name: "nodetime-paper",
  type: "light",
  colors: {
    "editor.background": "#F7FBEF",
    "editor.foreground": "#2A3B22",
  },
  tokenColors: [
    { scope: ["keyword", "keyword.control", "storage.type", "storage.modifier"],
      settings: { foreground: "#4A7A1E" } },            // 橄榄绿:关键字
    { scope: ["string", "string.quoted", "string.template"],
      settings: { foreground: "#8A6D1E" } },             // 暖橄榄金:字符串
    { scope: ["comment", "comment.line", "comment.block"],
      settings: { foreground: "#93A37E", fontStyle: "italic" } }, // 灰绿:注释
    { scope: ["entity.name.function", "support.function"],
      settings: { foreground: "#2F6B4F" } },             // 松绿:函数名
    { scope: ["constant.numeric", "constant.language"],
      settings: { foreground: "#9A5B2D" } },             // 陶土橙:数字(唯一暖点缀)
    { scope: ["entity.name.type", "entity.name.class", "support.type"],
      settings: { foreground: "#3F6212" } },             // 深柠檬:类型
    { scope: ["variable", "variable.other.property", "meta.property-name"],
      settings: { foreground: "#43552F" } },             // 苔绿:属性/变量
    { scope: ["punctuation", "meta.brace", "keyword.operator"],
      settings: { foreground: "#5C6E4A" } },             // 灰橄榄:符号
  ],
} satisfies ThemeInput

const PAPER: [ThemeInput, ThemeInput] = [paperTheme, paperTheme]

export function Md({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className}>
      <Streamdown
        shikiTheme={PAPER}
        plugins={{ code: codeEngine }}
        components={mdComponents}
      >
        {linkifyFileLine(text)}
      </Streamdown>
    </div>
  )
}
