/** 统一 Markdown 渲染(ADR 位:2026-12-04 方案 A,Orca 同款)。
 *
 * streamdown = react-markdown 生态 + AI 流式优化(未闭合语法优雅降级,
 * 边跑边显示不闪跳)+ 内置排版与 highlight.js 代码高亮。聊天正文、
 * plan 文本、文件预览共用本组件——与 Orca「预览与正文同渲染器」同构。
 *
 * 渲染纪律:远程图片不自动加载——CC 回复/项目文件可被注入内容影响,
 * ![](https://…) 的自动请求会泄露管理员 IP/阅读时点。
 */
import { Streamdown } from "streamdown"

const noRemoteImages = {
  img: ({ alt }: { alt?: string }) => (
    <span className="mx-0.5 rounded bg-muted px-1 py-0.5 text-[11px] text-muted-foreground">
      🖼 {alt || "图片"}(未自动加载)
    </span>
  ),
}

export function Md({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className}>
      <Streamdown components={noRemoteImages}>{text}</Streamdown>
    </div>
  )
}
