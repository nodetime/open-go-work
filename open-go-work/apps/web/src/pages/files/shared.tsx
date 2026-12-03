/** 文件栏/仓库面板共享逻辑(desktop/mobile 同源,只分皮):
 *  目录浏览/预览编辑/增删上传的状态机 + git 状态/差异/提交/同步全链路;
 *  两版 UI 只做渲染,禁止复制逻辑。 */
import { useCallback, useEffect, useRef, useState } from "react"
import type { FileContent, FileEntry } from "@/lib/filesApi"
import {
  fetchGitDiff,
  fetchGitRepos,
  fetchGitStatus,
  gitCommit,
  gitDiscard,
  gitSync,
  type GitEntry,
  type GitRepo,
  type GitStatus,
} from "@/lib/gitApi"
import { cn } from "@/lib/utils"

/** 文件栏(Codex 风):数据源注入(项目工作区 / 插件目录同一套 UI)。
 *  浏览态 = 面包屑 + 目录列表,预览态 = 文件内容(文本可编辑/图片直显)。 */
export interface FileSource {
  files: (path: string) => Promise<FileEntry[]>
  file: (path: string) => Promise<FileContent>
  save?: (path: string, content: string) => Promise<void>
  upload?: (path: string, f: File) => Promise<void>
  mkdir?: (path: string) => Promise<void>
  remove?: (path: string) => Promise<void>
  /** 有值 = 项目工作区:文件 tab 旁出「仓库」tab(人类 git 操作)。 */
  projectId?: number
}

/** 文件栏 Props 契约:两版共用(调用方:对话页/插件页侧挂,弹出即用)。 */
export interface FilePanelProps {
  source: FileSource | null
  onClose?: () => void
}

/** 仓库面板 Props 契约:两版共用。 */
export interface GitPaneProps {
  projectId: number
  onMsg: (s: string) => void
}

/** 文件栏主逻辑:目录加载 + 预览/编辑 + 增删上传;错误回执走 msg。 */
export function useFilePanel(source: FileSource | null) {
  const [path, setPath] = useState("")
  const [tab, setTab] = useState<"files" | "git" | "sites" | "terminal">("files")
  const [entries, setEntries] = useState<FileEntry[]>([])
  const [preview, setPreview] = useState<{ path: string; content: FileContent } | null>(null)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)

  const load = useCallback(() => {
    if (source == null) return
    source
      .files(path)
      .then(setEntries)
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取目录失败"))
  }, [source, path])

  useEffect(load, [load])

  /** 相对当前目录拼全路径。 */
  const full = (name: string) => (path ? `${path}/${name}` : name)

  /** 点文件:拉内容进预览态。 */
  function open(name: string) {
    if (source == null) return
    setMsg("")
    source
      .file(full(name))
      .then((content) => {
        setPreview({ path: full(name), content })
        setEditing(false)
      })
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取失败"))
  }

  async function save() {
    if (source?.save == null || preview == null) return
    try {
      await source.save(preview.path, draft)
      setPreview({
        path: preview.path,
        content: { ...preview.content, content: draft, truncated: false },
      })
      setEditing(false)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存失败")
    }
  }

  async function remove(name: string, isDir: boolean) {
    if (source?.remove == null) return
    const warn = isDir ? `删除目录「${name}」及其全部内容?` : `删除文件「${name}」?`
    if (!confirm(`${warn}不可恢复。`)) return
    try {
      await source.remove(full(name))
      if (preview?.path === full(name)) setPreview(null)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "删除失败")
    }
  }

  async function doUpload(f: File) {
    if (source?.upload == null) return
    try {
      await source.upload(path, f)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "上传失败")
    }
  }

  function newFolder() {
    if (source?.mkdir == null) return
    const name = prompt("新目录名(可含子路径,如 a/b)")
    if (!name) return
    void source
      .mkdir(full(name))
      .then(load)
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  function newFile() {
    if (source?.save == null) return
    const name = prompt("新文件名(如 notes.md)")
    if (!name) return
    void source
      .save(full(name), "")
      .then(() => open(name))
      .then(() => load())
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  /** 进编辑态:草稿取当前预览内容(两版共用入口)。 */
  function startEdit() {
    if (preview == null) return
    setDraft(preview.content.content)
    setEditing(true)
  }

  const crumbs = path ? path.split("/") : []

  return {
    path, setPath, tab, setTab, entries, preview, setPreview,
    editing, setEditing, draft, setDraft, msg, setMsg, fileInput,
    load, full, open, save, remove, doUpload, newFolder, newFile, startEdit, crumbs,
  }
}

/** 仓库面板主逻辑(Cursor SCM / Codex Review 的公共集,砍到微信管理台能扛的粒度):
 *  分支+领先落后 → 改动清单(M/A/D/? 标记)→ 点开看 diff → 圈定提交或放弃
 *  → push/pull 同步。hunk 级操作与 branch 切换不做(重、低频)。回执走 onMsg。 */
export function useGitPane(projectId: number, onMsg: (s: string) => void) {
  const [status, setStatus] = useState<GitStatus | null>(null)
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

  /** 圈选切换。 */
  function toggle(path: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }

  /** 点行看 diff(再点收起);未跟踪无 diff,留占位由 UI 标注。 */
  function openDiff(e: GitEntry) {
    if (diffOf === e.path) {
      setDiffOf(null)
      return
    }
    setDiffOf(e.path)
    if (e.mark === "?") return
    fetchGitDiff(projectId, e.path, repo)
      .then((d) => setDiff(d.diff))
      .catch((err) => onMsg(err instanceof Error ? err.message : "读取差异失败"))
  }

  /** 提交:圈选若干或全留空(smart commit 全量)。 */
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

  /** 放弃:跟踪文件还原 HEAD,未跟踪删除(不可恢复,强确认)。 */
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

  /** push / pull(pull 走 --ff-only)。 */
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

  return {
    status, repos, repo, setRepo, selected, diffOf, diff,
    msgDraft, setMsgDraft, busy, load, toggle, openDiff, commit, discard, sync,
  }
}

/** 非仓库提示:嵌套仓库给外层根短名(末两段),普通非仓库为 null;文案两版各自排版。 */
export function nestedRootShort(status: GitStatus): string | null {
  return status.nested_root ? status.nested_root.split("/").slice(-2).join("/") : null
}

/** 改动标记配色(M/A/D/R/?);未跟踪显示 U 徽标。 */
export const MARK_STYLE: Record<string, string> = {
  M: "text-yellow-600 dark:text-yellow-400",
  A: "text-green-600 dark:text-green-400",
  D: "text-destructive",
  R: "text-blue-600 dark:text-blue-400",
  "?": "text-muted-foreground",
}

export function markBadge(mark: string) {
  return mark === "?" ? "U" : mark
}

/** diff 视图(两版共用渲染):+绿/-红/@@蓝,横向滚动读长行。 */
export function DiffView({ diff, className }: { diff: string; className?: string }) {
  return (
    <pre
      className={cn(
        "overflow-x-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-[10.5px] leading-relaxed",
        className
      )}
    >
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

/** 字节数人性化(列表/预览用)。 */
export function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
