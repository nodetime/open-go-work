/** 仓库面板(Cursor SCM / Codex Review 的公共集,砍到微信管理台能扛的粒度):
 * 分支+领先落后 → 改动清单(M/A/D/? 标记)→ 点开看 diff → 圈定提交或放弃
 * → push/pull 同步。hunk 级操作与 branch 切换不做(重、低频)。
 */
import { useCallback, useEffect, useState } from "react"
import {
  fetchGitDiff,
  fetchGitRepos,
  fetchGitStatus,
  gitCommit,
  gitDiscard,
  gitSync,
  type GitEntry,
  type GitRepo,
} from "@/lib/gitApi"
import { cn } from "@/lib/utils"
import { ArrowDownUp, Check, ChevronRight, RefreshCw, Undo2, X } from "lucide-react"

const MARK_STYLE: Record<string, string> = {
  M: "text-yellow-600 dark:text-yellow-400",
  A: "text-green-600 dark:text-green-400",
  D: "text-destructive",
  R: "text-blue-600 dark:text-blue-400",
  "?": "text-muted-foreground",
}

function markBadge(mark: string) {
  return mark === "?" ? "U" : mark
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="overflow-x-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-[10.5px] leading-relaxed">
      {diff.split("\n").map((l, i) => (
        <div
          key={i}
          className={cn(
            "whitespace-pre px-1",
            l.startsWith("+") && !l.startsWith("+++")
              ? "bg-green-500/10 text-green-700 dark:text-green-400"
              : l.startsWith("-") && !l.startsWith("---")
                ? "bg-red-500/10 text-red-700 dark:text-red-400"
                : l.startsWith("@@")
                  ? "text-blue-600 dark:text-blue-400"
                  : "text-muted-foreground"
          )}
        >
          {l || " "}
        </div>
      ))}
    </pre>
  )
}

export function GitPane({ projectId, onMsg }: { projectId: number; onMsg: (s: string) => void }) {
  const [status, setStatus] = useState<Awaited<ReturnType<typeof fetchGitStatus>> | null>(null)
  const [repos, setRepos] = useState<GitRepo[]>([])
  const [repo, setRepo] = useState("") // "" = 项目根;切换子仓库全链路跟着走
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [diffOf, setDiffOf] = useState<string | null>(null)
  const [diff, setDiff] = useState("")
  const [msgDraft, setMsgDraft] = useState("")
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    fetchGitStatus(projectId, repo)
      .then((s) => {
        setStatus(s)
        setSelected(new Set()) // 重载即清圈选(旧选择可能已失效)
        setDiffOf(null)
      })
      .catch((e) => onMsg(e instanceof Error ? e.message : "读取仓库状态失败"))
  }, [projectId, repo, onMsg])

  useEffect(load, [load])

  // 仓库清单:挂载拉一次。根不是仓库(普通项目)时自动落到第一个子仓库——
  // repos/ 约定下的项目,面板一打开就是可操作状态,不弹「不是 git 仓库」
  useEffect(() => {
    fetchGitRepos(projectId)
      .then(({ repos }) => {
        setRepos(repos)
        if (repos.length && !repos.some((r) => r.path === "")) setRepo(repos[0].path)
      })
      .catch(() => onMsg("读取仓库清单失败"))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在挂载时拉一次
  }, [projectId])

  function toggle(path: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }

  function openDiff(e: GitEntry) {
    if (diffOf === e.path) {
      setDiffOf(null)
      return
    }
    setDiffOf(e.path)
    if (e.mark === "?") {
      setDiffOf(e.path) // 未跟踪无 diff,展示占位
      return
    }
    fetchGitDiff(projectId, e.path, repo)
      .then((d) => setDiff(d.diff))
      .catch((err) => onMsg(err instanceof Error ? err.message : "读取差异失败"))
  }

  async function commit() {
    if (!msgDraft.trim()) return onMsg("写一句提交信息再提交")
    setBusy(true)
    try {
      const r = await gitCommit(projectId, msgDraft.trim(), [...selected], repo)
      onMsg(`已提交:${r.summary}`)
      setMsgDraft("")
      load()
    } catch (e) {
      onMsg(e instanceof Error ? e.message : "提交失败")
    } finally {
      setBusy(false)
    }
  }

  async function discard(paths: string[]) {
    if (!paths.length) return onMsg("先勾选要放弃的文件")
    const one = paths.length === 1 ? `「${paths[0]}」` : `${paths.length} 个文件`
    if (!window.confirm(`放弃 ${one} 的改动?跟踪文件还原到上次提交,新文件直接删除,不可恢复。`))
      return
    setBusy(true)
    try {
      await gitDiscard(projectId, paths, repo)
      onMsg("已放弃")
      load()
    } catch (e) {
      onMsg(e instanceof Error ? e.message : "放弃失败")
    } finally {
      setBusy(false)
    }
  }

  async function sync(op: "push" | "pull") {
    setBusy(true)
    try {
      const r = await gitSync(projectId, op, repo)
      onMsg(op === "push" ? `已推送:${r.summary}` : `已拉取:${r.summary}`)
      load()
    } catch (e) {
      onMsg(e instanceof Error ? e.message : "同步失败")
    } finally {
      setBusy(false)
    }
  }

  if (status && !status.is_repo) {
    return (
      <p className="px-1 py-6 text-center text-xs leading-relaxed text-muted-foreground">
        {status.nested_root ? (
          <>
            本项目目录嵌在外层仓库里
            <span className="mx-1 font-mono text-[10px] text-muted-foreground/70">
              {status.nested_root.split("/").slice(-2).join("/")}
            </span>
            ,它的改动被外层忽略、不会出现在这里。
            <br />
            子目录里的独立仓库请用「从 Git 导入」单独建项目跟踪。
          </>
        ) : (
          <>该项目不是 git 仓库——新建项目时选「从 Git 导入」即得仓库项目。</>
        )}
      </p>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto py-2">
      {/* 分支行:仓库选择(多仓才出)+ branch + ahead/behind + 同步 */}
      <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        {repos.length > 1 && (
          <select
            value={repo}
            onChange={(e) => setRepo(e.target.value)}
            title="选择仓库"
            className="max-w-32 shrink-0 rounded-sm bg-muted/50 px-1 py-0.5 font-medium text-foreground outline-none transition-colors hover:bg-muted"
          >
            {repos.map((r) => (
              <option key={r.path} value={r.path}>{r.name}</option>
            ))}
          </select>
        )}
        <span className="truncate font-medium text-foreground">{status?.branch || "…"}</span>
        {(status?.ahead ?? 0) > 0 && <span className="text-green-600 dark:text-green-400">↑{status!.ahead}</span>}
        {(status?.behind ?? 0) > 0 && <span className="text-blue-600 dark:text-blue-400">↓{status!.behind}</span>}
        <span className="ml-auto flex items-center gap-0.5">
          <button
            title="拉取(pull --ff-only)"
            disabled={busy}
            onClick={() => void sync("pull")}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
          >
            <ArrowDownUp className="size-3.5 rotate-180" strokeWidth={1.75} />
          </button>
          <button
            title="推送(push)"
            disabled={busy}
            onClick={() => void sync("push")}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
          >
            <ArrowDownUp className="size-3.5" strokeWidth={1.75} />
          </button>
          <button
            title="刷新"
            onClick={load}
            className="rounded p-1 transition-colors hover:bg-muted hover:text-foreground"
          >
            <RefreshCw className="size-3.5" strokeWidth={1.75} />
          </button>
        </span>
      </div>

      {/* 改动清单:圈选 → 提交/放弃;点行看 diff */}
      {status?.entries.length ? (
        <div className="space-y-0.5">
          {status.entries.map((e) => (
            <div key={e.path}>
              <div
                className={cn(
                  "group/ge flex items-center gap-1.5 rounded-md px-1.5 py-1.5 text-[12px] transition-colors",
                  diffOf === e.path ? "bg-muted" : "hover:bg-muted/50"
                )}
              >
                <button
                  onClick={() => toggle(e.path)}
                  className={cn(
                    "flex size-3.5 shrink-0 items-center justify-center rounded border transition-colors",
                    selected.has(e.path)
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border hover:border-primary/50"
                  )}
                >
                  {selected.has(e.path) && <Check className="size-2.5" strokeWidth={3} />}
                </button>
                <button
                  onClick={() => openDiff(e)}
                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                >
                  <span className={cn("w-3 shrink-0 font-mono text-[10px] font-bold", MARK_STYLE[e.mark] ?? "")}>
                    {markBadge(e.mark)}
                  </span>
                  <span className="truncate text-foreground/80">{e.path}</span>
                </button>
                <button
                  title="放弃此文件改动"
                  disabled={busy}
                  onClick={() => void discard([e.path])}
                  className="hidden rounded p-0.5 text-muted-foreground/50 transition-colors hover:bg-destructive/10 hover:text-destructive group-hover/ge:block"
                >
                  <X className="size-3" strokeWidth={2} />
                </button>
              </div>
              {diffOf === e.path && (
                <div className="px-1 pb-1.5">
                  {e.mark === "?" ? (
                    <p className="rounded-md border border-dashed border-border px-2 py-1.5 text-[11px] text-muted-foreground">
                      新文件(未跟踪),提交后纳入仓库。
                    </p>
                  ) : (
                    <DiffView diff={diff} />
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        <p className="flex items-center justify-center gap-1.5 py-6 text-[11px] text-muted-foreground">
          <ChevronRight className="size-3" /> 工作区干净,没有待提交的改动
        </p>
      )}

      {/* 提交条:圈选若干或全留空(smart commit 全量) */}
      <div className="sticky bottom-0 mt-auto flex items-end gap-1.5 border-t border-border bg-background/95 pt-2 pb-1">
        <textarea
          value={msgDraft}
          onChange={(e) => setMsgDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void commit()
            }
          }}
          rows={1}
          placeholder={selected.size ? `提交勾选的 ${selected.size} 个文件…` : "提交信息(空勾选=全部改动)"}
          className="max-h-24 min-h-8 flex-1 resize-none rounded-md border border-input bg-card px-2 py-1.5 text-xs outline-none focus:border-primary/50"
        />
        <button
          title="提交"
          disabled={busy || !status?.entries.length}
          onClick={() => void commit()}
          className="flex size-8 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-40"
        >
          <Check className="size-4" strokeWidth={2} />
        </button>
        <button
          title="放弃勾选的改动"
          disabled={busy || !selected.size}
          onClick={() => void discard([...selected])}
          className="flex size-8 shrink-0 items-center justify-center rounded-md border border-input text-muted-foreground transition-colors hover:border-destructive/50 hover:text-destructive disabled:opacity-40"
        >
          <Undo2 className="size-3.5" strokeWidth={1.75} />
        </button>
      </div>
    </div>
  )
}
