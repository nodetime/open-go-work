import { useEffect } from "react"
import Markdown from "react-markdown"
import { X } from "lucide-react"

/** 文档查看弹层:审批卡/方案卡上「点开看全文」——markdown 沉浸阅读。

 * 点背景/Esc/× 关闭;正文样式与聊天回复同款(复制 TurnView 的 md 类串,
 * UI 类不抽共享层:两处演进节奏不同,重复优于耦合)。
 */

// 与 ChatPage.TurnView 的 md 排版一致(轻改:正文 14px 稍紧凑)
const MD_CLASS =
  "text-[14px] leading-relaxed [&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_pre]:font-mono [&_pre]:text-xs [&_code]:break-all [&_code]:font-mono [&_code]:text-[13px] [&_a]:break-all [&_a]:text-primary [&_a]:underline [&_p]:my-2 [&_p]:break-words [&_li]:break-words [&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5 [&_h1]:mt-4 [&_h1]:text-lg [&_h2]:mt-4 [&_h2]:font-semibold [&_h3]:mt-3 [&_h3]:font-medium [&_table]:my-2.5 [&_table]:block [&_table]:overflow-x-auto [&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground"

const NO_REMOTE_IMAGES = { img: () => null }

export function DocViewer({
  title,
  body,
  onClose,
}: {
  title: string
  body: string
  onClose: () => void
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-xl border border-border bg-card shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center gap-2 border-b border-border px-4 py-2.5">
          <span className="truncate text-sm font-medium">{title}</span>
          <button
            className="ml-auto rounded p-1 text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground"
            onClick={onClose}
            title="关闭 (Esc)"
          >
            <X className="size-4" strokeWidth={1.75} />
          </button>
        </div>
        <div className="overflow-y-auto px-4 py-3">
          <div className={MD_CLASS}>
            <Markdown components={NO_REMOTE_IMAGES}>{body}</Markdown>
          </div>
        </div>
      </div>
    </div>
  )
}
