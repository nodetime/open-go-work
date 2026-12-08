/** 每轮更改(参照 Orca「在回复下方显示每轮更改的文件及其行数」):
 *  一行合计「N 个已更改的文件 +A -R」,逐文件增删行数,点开按需拉取这一轮对它的 diff。
 *  合计、折叠与行号在 lib/turnChanges(纯函数,有单测),这里只管呈现与按需加载。 */
import { useState } from "react"
import { ChevronRight, FileDiff } from "lucide-react"
import { fetchTurnDiff, type ChangedFile, type TurnDiff } from "@/lib/sessionsApi"
import { changeTotals, diffRows, splitVisible } from "@/lib/turnChanges"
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

function DiffView({ diff }: { diff: TurnDiff }) {
  const rows = diffRows(diff.hunks)
  if (rows.length === 0) {
    return <p className="px-2 py-1 text-muted-foreground">没有可显示的差异</p>
  }
  return (
    <div className="max-h-80 overflow-auto rounded-md bg-muted/40 py-1 font-mono text-[11px] leading-relaxed">
      {rows.map((row) =>
        row.kind === "gap" ? (
          <div key={row.key} className="px-2 text-muted-foreground/60">
            ...
          </div>
        ) : (
          <div
            key={row.key}
            className={cn(
              "flex min-w-0",
              row.kind === "add" && "bg-grow/15",
              row.kind === "del" && "bg-destructive/10",
            )}
          >
            <span className="w-9 shrink-0 select-none pr-1 text-right text-muted-foreground/60">
              {row.oldNo ?? ""}
            </span>
            <span className="w-9 shrink-0 select-none pr-1 text-right text-muted-foreground/60">
              {row.newNo ?? ""}
            </span>
            <span className="w-3 shrink-0 select-none text-muted-foreground">
              {row.kind === "add" ? "+" : row.kind === "del" ? "-" : ""}
            </span>
            <span className="min-w-0 flex-1 whitespace-pre-wrap break-all pr-2">{row.text}</span>
          </div>
        ),
      )}
    </div>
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
        aria-expanded={open}
        title={file.path}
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
          {state.kind === "done" && <DiffView diff={state.diff} />}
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
