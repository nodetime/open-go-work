/** 每轮更改(参照 Orca「在回复下方显示每轮更改的文件及其行数」):
 *  一行合计「N 个已更改的文件 +A -R」,逐文件增删行数,点开按需拉取这一轮对它的 diff。
 *  合计、折叠与行号在 lib/turnChanges(纯函数,有单测),这里只管呈现与按需加载。
 *  右键/长按文件条目 → 广播 ogw:open-diff:chat 页拉开文件侧栏,以轮快照 diff
 *  落在大视图(卡片里的内嵌 diff 高度受限,看大改动憋屈)。 */
import { useRef, useState } from "react"
import { ChevronRight, FileDiff } from "lucide-react"
import { fetchTurnDiff, type ChangedFile, type TurnDiff } from "@/lib/sessionsApi"
import { changeTotals, diffRows, splitVisible } from "@/lib/turnChanges"
import { HunksDiffView } from "@/pages/files/shared"
import { cn } from "@/lib/utils"

function LineDelta({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="shrink-0 tabular-nums">
      <span className="text-grow-ink">+{added}</span>{" "}
      <span className="text-destructive">-{removed}</span>
    </span>
  )
}

type DiffState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "done"; diff: TurnDiff }

/** 广播侧栏大 diff(右键与长按共用):负载带绝对路径,消费端(chat 页)换算项目相对。 */
function openInPane(sessionId: number, turnNo: number, abs: string) {
  window.dispatchEvent(
    new CustomEvent("ogw:open-diff", { detail: { abs, sessionId, turnNo } }),
  )
}

/** 单个文件:点开时才请求一次 diff 并留在组件里(不进每次推送)。 */
function FileChangeRow({ sessionId, turnNo, file }: {
  sessionId: number
  turnNo: number
  file: ChangedFile
}) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<DiffState>({ kind: "idle" })
  // 长按计时器:500ms 到点即广播;移动/抬手即取消(滚动不吃长按)
  const press = useRef<number | null>(null)
  const cancelPress = () => {
    if (press.current != null) window.clearTimeout(press.current)
    press.current = null
  }
  async function toggle() {
    const next = !open
    setOpen(next)
    if (!next || state.kind === "loading" || state.kind === "done") return
    setState({ kind: "loading" })
    try {
      setState({ kind: "done", diff: await fetchTurnDiff(sessionId, turnNo, file.path) })
    } catch (e) {
      setState({ kind: "error", message: e instanceof Error ? e.message : String(e) })
    }
  }
  return (
    <li className="min-w-0">
      <button
        onClick={() => void toggle()}
        onContextMenu={(e) => {
          e.preventDefault()
          openInPane(sessionId, turnNo, file.path)
        }}
        onTouchStart={() => {
          cancelPress()
          press.current = window.setTimeout(
            () => openInPane(sessionId, turnNo, file.path), 500)
        }}
        onTouchMove={cancelPress}
        onTouchEnd={cancelPress}
        aria-expanded={open}
        title={`${file.path}\n左键:展开内嵌 diff;右键/长按:侧栏大 diff`}
        className="flex w-full min-w-0 items-center gap-1.5 rounded px-1 py-0.5 text-left transition-colors hover:bg-muted/50 active:bg-muted"
      >
        <ChevronRight
          className={cn("size-3 shrink-0 text-muted-foreground transition-transform", open && "rotate-90")}
        />
        {/* dir=rtl 让超长路径从左侧截断(文件名是辨识段);前置 LRM 钉住方向 */}
        <code dir="rtl" className="min-w-0 flex-1 truncate font-mono text-[11px] text-foreground/85">
          {"‎" + file.path}
        </code>
        {file.partial && <span className="shrink-0 text-[10px] text-muted-foreground/70">部分</span>}
        <LineDelta added={file.added ?? 0} removed={file.removed ?? 0} />
      </button>
      {open && (
        <div className="mt-0.5 mb-1 pl-4">
          {state.kind === "loading" && <p className="px-2 py-1 text-muted-foreground">加载中</p>}
          {state.kind === "error" && (
            <p className="px-2 py-1 text-destructive">diff 加载失败:{state.message}</p>
          )}
          {state.kind === "done" &&
            (diffRows(state.diff.hunks).length === 0 ? (
              <p className="px-2 py-1 text-muted-foreground">没有可显示的差异</p>
            ) : (
              <HunksDiffView
                hunks={state.diff.hunks}
                className="max-h-80 rounded-md bg-muted/40 py-1"
              />
            ))}
        </div>
      )}
    </li>
  )
}

export interface TurnChangesProps {
  sessionId: number
  turnNo: number
  files: ChangedFile[]
}

/** 回答下方的每轮更改块:默认列 20 个文件,多了「再显示 N 个文件」。 */
export function TurnChanges({ sessionId, turnNo, files }: TurnChangesProps) {
  const [expanded, setExpanded] = useState(false)
  const totals = changeTotals(files)
  const { visible, hidden } = splitVisible(files, expanded)
  return (
    <div className="mt-3 min-w-0 text-xs">
      <div className="flex min-w-0 items-center gap-1.5 px-1 pb-1 text-muted-foreground">
        <FileDiff className="size-3.5 shrink-0" strokeWidth={1.75} />
        <span className="min-w-0 truncate">{files.length} 个已更改的文件</span>
        <LineDelta added={totals.added} removed={totals.removed} />
        {totals.partial && <span className="shrink-0 text-muted-foreground/70">部分差异</span>}
        <span
          className="ml-auto shrink-0 text-[10px] text-muted-foreground/50"
          title="右键(手机长按)文件 → 侧栏大 diff"
        >
          右键放大
        </span>
      </div>
      <ul className="space-y-0.5">
        {visible.map((file) => (
          <FileChangeRow key={file.path} sessionId={sessionId} turnNo={turnNo} file={file} />
        ))}
      </ul>
      {hidden > 0 && (
        <button
          onClick={() => setExpanded(true)}
          className="mt-0.5 rounded px-1 py-0.5 text-muted-foreground transition-colors hover:bg-muted/50 hover:text-foreground"
        >
          再显示 {hidden} 个文件
        </button>
      )}
    </div>
  )
}
