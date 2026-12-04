/** 统一 Markdown 渲染(2026-12-04 方案 A,Orca 同款 streamdown)。
 *
 * 高亮引擎在独立包 @streamdown/code(依赖 shiki)——不装则代码块永远
 * 显示未着色 fallback(22:15 实弹踩过)。浅色页面统一 github-light
 * 双主题:代码块白底融入正文,不再一块块深色(用户拍板美观第一)。
 * 远程图片纪律:不自动加载(防管理员 IP/阅读时点泄露)。
 */
import { code } from "@streamdown/code"
import { Streamdown } from "streamdown"

const noRemoteImages = {
  img: ({ alt }: { alt?: string }) => (
    <span className="mx-0.5 rounded bg-muted px-1 py-0.5 text-[11px] text-muted-foreground">
      🖼 {alt || "图片"}(未自动加载)
    </span>
  ),
}

const LIGHT: ["github-light", "github-light"] = ["github-light", "github-light"]

export function Md({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className}>
      <Streamdown
        shikiTheme={LIGHT}
        plugins={{ code }}
        components={noRemoteImages}
      >
        {text}
      </Streamdown>
    </div>
  )
}
