/** 文件栏/仓库面板共享逻辑(desktop/mobile 同源,只分皮):
 *  目录浏览/预览编辑/增删上传的状态机 + git 状态/差异/提交/同步全链路;
 *  两版 UI 只做渲染,禁止复制逻辑。
 *  选中引用链的前半段(2026-12-05 P0)也在这层:源码态 CodeLines 行号化
 *  渲染(data-line 锚)、selectionLines 选区坐标 DOM 胶水、FilePreviewBody
 *  各态外包 QuotePopover 选中浮层(侧栏/全屏两处共用)、useFilePanel.openAt
 *  跳转接口、预览滚动位置会话级记忆(source/md 态)。 */
import { useCallback, useEffect, useRef, useState, type ReactNode, type Ref, type UIEventHandler } from "react"
import { Md } from "@/components/Md"
import { HtmlAnnotate } from "@/components/HtmlAnnotate"
import type { FileContent, FileEntry, FileSearchItem, FileSearchResponse, GrepHit, GrepResponse } from "@/lib/filesApi"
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
import { lineRange, parseDataLine } from "@/lib/quote"
import { hlSegments } from "@/lib/searchHl"
import { cn } from "@/lib/utils"
import { QuotePopover } from "@/components/QuotePopover"
import { fetchTurnDiff } from "@/lib/sessionsApi"
import { diffRows } from "@/lib/turnChanges"
import type { DiffHunk } from "@/lib/sessionsApi"

/** 文件栏(Codex 风):数据源注入(项目工作区 / 插件目录同一套 UI)。
 *  浏览态 = 面包屑 + 目录列表,预览态 = 文件内容(文本可编辑/图片直显)。 */
export interface FileSource {
  files: (path: string) => Promise<FileEntry[]>
  file: (path: string) => Promise<FileContent>
  save?: (path: string, content: string) => Promise<void>
  upload?: (path: string, f: File) => Promise<void>
  mkdir?: (path: string) => Promise<void>
  remove?: (path: string) => Promise<void>
  /** 按文件名递归搜索(快链路:打字即走)。缺省 = 该源不支持搜索。 */
  search?: (q: string) => Promise<FileSearchResponse>
  /** 全文搜索(慢链路:显式触发)。缺省 = 不支持。 */
  grep?: (q: string) => Promise<GrepResponse>
  /** 有值 = 项目工作区:文件 tab 旁出「仓库」tab(人类 git 操作)。 */
  projectId?: number
  /** 有值 = 项目归属机器不可用:隐藏仓库/终端 tab(写操作由数据源省略 save 等方法体现) */
  lockReason?: string
}

/** 文件栏 Props 契约:两版共用(调用方:对话页/插件页侧挂,弹出即用)。 */
export interface FilePanelProps {
  source: FileSource | null
  onClose?: () => void
  /** 事件桥待跳转目标(B5,§5.2):chat 页监听 ogw:open-file(Md 链接/
   *  引用 chip 点击)后以 state+prop 下传,面板挂载/目标变化时消费并调
   *  fp.openAt(源码态 + 滚到行居中 + 行高亮)。必须在页面级监听再下传,
   *  不能面板内监听——面板是 filesOpen 条件挂载,事件派发时面板可能
   *  还没挂,面板内监听会错过。null = 无待跳转。 */
  pendingOpen?: { path: string; line?: number } | null
  /** 事件桥待开 diff 目标(每轮更改右键):同 pendingOpen 的下传模式,
   *  消费端是 fp.openDiffFull(轮快照 diff 大视图)。 */
  pendingDiff?: { rel: string | null; sessionId: number; turnNo: number; abs: string } | null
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
  const [viewMode, setViewMode] = useState<"preview" | "source" | "diff">("preview")
  const [diffText, setDiffText] = useState<string | null>(null) // null=未拉,=""=无改动
  // 轮快照 diff(「每轮更改」右键进来的):非空时 diff 态优先渲染它——服务端
  // 每轮自动提交,git 相对 HEAD 的未提交改动几乎恒空,看「这轮改了什么」
  // 只能走轮快照。diffLabel 标注数据来源,不让用户猜在看什么。
  const [diffHunks, setDiffHunks] = useState<DiffHunk[] | null>(null)
  const [diffPartial, setDiffPartial] = useState(false)
  const [diffLabel, setDiffLabel] = useState("")
  const [fsOpen, setFsOpen] = useState(false)
  // 跳转高亮行(openAt 设置;null=无)。CodeLines 按 highlight===行号 加高亮类,
  // 同时压制滚动记忆恢复一次——跳转定位优先于回到上次读到的位置
  const [highlight, setHighlight] = useState<number | null>(null)

  /** 切换预览模式;切 diff 时懒拉该文件相对 HEAD 的改动(缓存到换文件)。
   *  已带轮快照 diff(右键进来的)则直接显示,不再走 git。 */
  function switchView(m: "preview" | "source" | "diff") {
    setViewMode(m)
    if (
      m === "diff" && diffText == null && diffHunks == null &&
      preview != null && source?.projectId != null
    ) {
      fetchGitDiff(source.projectId, preview.path)
        .then((r) => setDiffText(r.diff))
        .catch(() => setDiffText(""))
    }
  }
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)

  /** 换文件/收面板时清 diff 态(两类来源一并清)。 */
  function resetDiff() {
    setDiffText(null)
    setDiffHunks(null)
    setDiffPartial(false)
    setDiffLabel("")
  }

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
    openFull(full(name))
  }

  /** 全路径版 open(搜索结果点击用:path 来自搜索,不拼当前目录)。 */
  function openFull(p: string) {
    if (source == null) return
    setMsg("")
    source
      .file(p)
      .then((content) => {
        setPreview({ path: p, content })
        setEditing(false)
        setViewMode("preview") // html/md 打开即预览渲染
        resetDiff()
        setFsOpen(false)
        setHighlight(null) // 普通打开不跳行,滚动记忆接管位置
      })
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取失败"))
  }

  /** 事件桥跳转入口(§5.2,ogw:open-file 的落点):拉文件 → 源码态(行号化
   *  渲染才有 data-line 落点)→ 渲染后滚到目标行居中并高亮。
   *  本批只产出接口,B5 在 Desktop/Mobile 接事件闭环。 */
  function openAt(p: string, line?: number) {
    if (source == null) return
    setMsg("")
    source
      .file(p)
      .then((content) => {
        setPreview({ path: p, content })
        setEditing(false)
        setViewMode("source") // data-line 只在源码态渲染
        resetDiff()
        setFsOpen(false) // 与 open() 同族:换文件收全屏,querySelector 只剩侧栏一处落点
        setHighlight(line ?? null)
        if (line == null) return
        // 渲染后定位:React 提交先于 rAF 回调执行,此时 data-line 已挂出来
        requestAnimationFrame(() => {
          document
            .querySelector(`[data-line="${line}"]`)
            ?.scrollIntoView({ block: "center" })
        })
      })
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取失败"))
  }

  /** 右键「每轮更改」文件条目 → 侧栏大 diff(ogw:open-diff 事件桥的消费端)。
   *  数据源 = 该轮快照 diff(CC 补丁,fetchTurnDiff),不走 git——服务每轮
   *  自动提交,HEAD 未提交 diff 看不到「这轮改了什么」。
   *  rel 为空(文件在项目工作区外,如 ~/.claude 的记忆文件)时拉不到内容,
   *  用空占位进 diff 态:diff 只依赖 hunks,预览/源码态才需要内容。
   *  abs 是 CC 工具入参的绝对路径,turn diff 端点按它匹配。 */
  async function openDiffFull(
    rel: string | null, sessionId: number, turnNo: number, abs: string,
  ) {
    if (source == null) return
    setMsg("")
    setEditing(false)
    setFsOpen(false)
    setHighlight(null)
    const name = rel ?? abs
    let content: FileContent | null = null
    if (rel) {
      try {
        content = await source.file(rel)
      } catch {
        content = null // 已删/改名的文件:diff 仍可看(轮快照),内容不强求
      }
    } else {
      setMsg("文件在项目工作区外,仅显示本轮 diff")
    }
    try {
      const d = await fetchTurnDiff(sessionId, turnNo, abs)
      setPreview({
        path: name,
        content: content ?? { encoding: "text", content: "", truncated: false, size: 0 },
      })
      setDiffText(null) // git 链路作废,本文件 diff 已有轮快照
      setDiffHunks(d.hunks)
      setDiffPartial(d.partial)
      setDiffLabel(`第 ${turnNo} 轮改动`)
      setViewMode("diff")
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "diff 读取失败")
    }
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

  // ------------------------------------------------------------ 搜索(2026-12-06)
  // 双链路(学 Orca #56404 的性能红线):query 打字只走文件名快链路
  // (250ms 防抖,零文件 IO);全文是慢链路,Enter/按钮显式触发才有逐文件
  // 读取。query 换词时旧全文结果立即作废(grepHits 回 null)。
  const [query, setQuery] = useState("")
  const [results, setResults] = useState<FileSearchItem[]>([])
  const [resMeta, setResMeta] = useState<{ truncated: boolean; partial: boolean } | null>(null)
  const [searching, setSearching] = useState(false)
  const [grepHits, setGrepHits] = useState<GrepHit[] | null>(null)
  const [grepTruncated, setGrepTruncated] = useState(false)
  const [grepLoading, setGrepLoading] = useState(false)
  const searchSeq = useRef(0)
  const grepSeq = useRef(0)

  // 快链路:query 变化 → 防抖 250ms → search_names;过期响应丢弃(seq)
  useEffect(() => {
    const q = query.trim()
    const doSearch = source?.search // 局部收窄:闭包里 TS 不跟 source?.search 的判空
    setGrepHits(null) // 换词:旧全文结果作废,回到「Enter 搜内容」初始态
    setGrepTruncated(false)
    if (!q || doSearch == null) {
      searchSeq.current++
      setSearching(false)
      setResults([])
      setResMeta(null)
      return
    }
    setSearching(true)
    const seq = ++searchSeq.current
    const t = window.setTimeout(() => {
      doSearch(q)
        .then((r) => {
          if (seq !== searchSeq.current) return // 过期响应(用户已继续输入)
          setResults(r.items)
          setResMeta({ truncated: r.truncated, partial: r.partial })
        })
        .catch(() => {
          if (seq !== searchSeq.current) return
          setResults([])
          setResMeta(null)
          setMsg("搜索失败")
        })
        .finally(() => {
          if (seq === searchSeq.current) setSearching(false)
        })
    }, 250)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- source 引用稳定(页面级 useMemo)
  }, [query, source])

  /** 慢链路:全文搜索(显式触发)。 */
  function runGrep() {
    const q = query.trim()
    if (!q || source?.grep == null || grepLoading) return
    const seq = ++grepSeq.current
    setGrepLoading(true)
    source
      .grep(q)
      .then((r) => {
        if (seq !== grepSeq.current) return
        setGrepHits(r.hits)
        setGrepTruncated(r.truncated)
      })
      .catch(() => {
        if (seq !== grepSeq.current) return
        setGrepHits([])
        setMsg("内容搜索失败")
      })
      .finally(() => {
        if (seq === grepSeq.current) setGrepLoading(false)
      })
  }

  /** 清搜索回目录浏览(点目录结果跳入 / Esc / ×)。 */
  function clearSearch() {
    setQuery("")
  }

  const crumbs = path ? path.split("/") : []

  return {
    path, setPath, tab, setTab, entries, preview, setPreview,
    viewMode, setViewMode: switchView, fsOpen, setFsOpen, diffText,
    diffHunks, diffPartial, diffLabel,
    editing, setEditing, draft, setDraft, msg, setMsg, fileInput,
    highlight, openAt, openDiffFull,
    query, setQuery, results, resMeta, searching,
    grepHits, grepTruncated, grepLoading, runGrep, clearSearch,
    load, full, open, openFull, save, remove, doUpload, newFolder, newFile, startEdit, crumbs,
  }
}

/** 文件类型 → 预览渲染方式(项目空间的预览/源码双模式)。
 *  html=iframe 渲染;md=富文本渲染;其他文本=仅源码;word/excel/ppt 明确不做。 */
export function previewKind(path: string): "html" | "md" | null {
  const ext = path.toLowerCase().split(".").pop() ?? ""
  if (ext === "html" || ext === "htm") return "html"
  if (ext === "md" || ext === "markdown") return "md"
  return null
}

/** 选区 → 行段(§2.3 DOM 胶水层,供 QuotePopover 用):锚点/焦点节点各自
 *  向上找最近的 [data-line],解析与 min/max 合并走 quote.ts 纯函数(可直测);
 *  选区为空、任一端落在预览容器外或无行号(md 态渲染 DOM/行号列外)返回 null。 */
export function selectionLines(root: HTMLElement): { from: number; to: number } | null {
  const sel = window.getSelection()
  if (sel == null || sel.isCollapsed) return null
  return lineRange(lineOfNode(sel.anchorNode, root), lineOfNode(sel.focusNode, root))
}

/** 单端节点 → 行号:文本节点取宿主元素,再 closest 找行容器;越出 root 不认。 */
function lineOfNode(node: Node | null, root: HTMLElement): number | null {
  const el = node instanceof Element ? node : (node?.parentElement ?? null)
  const hit = el?.closest("[data-line]") ?? null
  if (hit == null || !root.contains(hit)) return null
  return parseDataLine(hit.getAttribute("data-line"))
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

/** 轮快照 diff 分块渲染(hunks 结构,非 git 文本流):对话内卡片与侧栏
 *  diff 大视图共用一份。行号两列(旧/新),分块之间以省略号相隔。 */
export function HunksDiffView({ hunks, className }: { hunks: DiffHunk[]; className?: string }) {
  const rows = diffRows(hunks)
  if (rows.length === 0) {
    return <p className="p-3 text-[11px] text-muted-foreground">这一轮没有留下可显示的差异</p>
  }
  return (
    <div className={cn("overflow-auto font-mono text-[11px] leading-relaxed", className)}>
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

/** 字节数人性化(列表/预览用)。 */
export function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

/** 搜索结果列表(2026-12-06,两版共用渲染):文件名组在上、全文组在下
 *  (学 Orca #49637/#56404:文件名答案短、一眼可扫,放上面;文本匹配带
 *  行号,点开直接落到那一行——openAt 的行号跳转链路)。
 *  目录部分淡化、命中段高亮;超限/未走完如实标注,不假装「无结果」。 */
export function SearchResultsList({
  fp,
  onOpenDir,
}: {
  fp: ReturnType<typeof useFilePanel>
  /** 目录结果点击(跳入目录并清搜索;两版各自接 setPath) */
  onOpenDir: (path: string) => void
}) {
  const q = fp.query.trim()
  const hl = (t: string, hitCls = "bg-yellow-200/60 dark:bg-yellow-500/30 rounded-[2px] px-0.5") =>
    hlSegments(t, q).map((s, i) =>
      s.hit ? (
        <mark key={i} className={cn("text-inherit", hitCls)}>
          {s.t}
        </mark>
      ) : (
        <span key={i}>{s.t}</span>
      ),
    )
  const resMeta = fp.resMeta

  return (
    <div className="min-h-0 flex-1 overflow-y-auto py-1">
      {/* 文件名组 */}
      <p className="px-3 pb-1 pt-1.5 text-[10px] font-medium text-muted-foreground">
        文件 {fp.searching ? "…" : fp.results.length ? `(${fp.results.length})` : ""}
        {resMeta?.truncated && <span className="font-normal"> · 超 100 条,已截断</span>}
        {resMeta?.partial && <span className="font-normal"> · 目录太大未走完,可能不全</span>}
      </p>
      {!fp.searching && fp.results.length === 0 && (
        <p className="px-3 py-1.5 text-[11px] text-muted-foreground">
          {resMeta ? (resMeta.partial ? "已搜到的范围内无匹配" : "无匹配文件") : "输入即搜文件名"}
        </p>
      )}
      {fp.results.map((r) => {
        const slash = r.path.lastIndexOf("/")
        const dir = slash >= 0 ? r.path.slice(0, slash + 1) : ""
        const base = slash >= 0 ? r.path.slice(slash + 1) : r.path
        return (
          <button
            key={r.path}
            className="flex w-full items-center gap-1.5 rounded-sm px-2 py-1 text-left hover:bg-muted/50"
            onClick={() => (r.is_dir ? onOpenDir(r.path) : fp.openFull(r.path))}
            title={r.path}
          >
            {r.is_dir ? (
              <FolderIcon />
            ) : (
              <FileIcon />
            )}
            <span className="min-w-0 flex-1 truncate text-xs">
              {dir && <span className="text-muted-foreground/60">{hl(dir)}</span>}
              <span className={r.is_dir ? "font-medium" : ""}>{hl(base)}</span>
            </span>
            {!r.is_dir && (
              <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/50">
                {fmtSize(r.size)}
              </span>
            )}
          </button>
        )
      })}

      {/* 全文组:显式触发(Enter / 按钮) */}
      <div className="mt-2 border-t border-border/60 pt-1.5">
        {fp.grepHits == null ? (
          fp.grepLoading ? (
            <p className="px-3 py-1 text-[11px] text-muted-foreground">内容搜索中…</p>
          ) : (
            <button
              className="mx-2 my-1 rounded-md border border-border px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/50 hover:text-primary"
              onClick={fp.runGrep}
            >
              在文件内容中搜索「{q.slice(0, 20)}」(Enter)
            </button>
          )
        ) : (
          <>
            <p className="px-3 pb-1 text-[10px] font-medium text-muted-foreground">
              内容 ({fp.grepHits.length})
              {fp.grepTruncated && <span className="font-normal"> · 超上限,已截断</span>}
            </p>
            {fp.grepHits.length === 0 && (
              <p className="px-3 py-1 text-[11px] text-muted-foreground">内容无匹配</p>
            )}
            {fp.grepHits.map((h, i) => (
              <button
                key={`${h.path}:${h.line}:${i}`}
                className="block w-full rounded-sm px-2 py-1 text-left hover:bg-muted/50"
                onClick={() => fp.openAt(h.path, h.line)}
                title={`${h.path}:${h.line}`}
              >
                <span className="block truncate font-mono text-[10px] text-muted-foreground/70">
                  {h.path}:{h.line}
                </span>
                <span className="block truncate font-mono text-[11px] text-foreground/80">
                  {hl(h.text, "bg-yellow-200/70 dark:bg-yellow-500/35 rounded-[2px]")}
                </span>
              </button>
            ))}
          </>
        )}
      </div>
    </div>
  )
}

/** 搜索行的小图标(不引 lucide,shared 无图标依赖;两版视觉一致)。 */
function FolderIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" className="size-3.5 shrink-0 text-primary/70">
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
    </svg>
  )
}

function FileIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" className="size-3.5 shrink-0 text-muted-foreground">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z" />
      <path d="M14 3v5h5" />
    </svg>
  )
}

/** 全屏看图层(两版共用):黑底居中,点图切换 适应/原尺寸。 */
export function ImageFullscreen({
  src,
  alt,
  onClose,
}: {
  src: string
  alt: string
  onClose: () => void
}) {
  const [native, setNative] = useState(false)
  return (
    <div className="anim-fade fixed inset-0 z-50 flex flex-col bg-black/92">
      <div className="flex items-center justify-end px-3 py-2">
        <button
          onClick={onClose}
          className="rounded-md p-1.5 text-white/60 hover:bg-white/10 hover:text-white"
          title="关闭"
        >
          ✕
        </button>
      </div>
      <div
        className={native ? "flex-1 overflow-auto" : "flex flex-1 items-center justify-center overflow-hidden p-2"}
        onClick={() => setNative((v) => !v)}
        title={native ? "点击回到适应窗口" : "点击看原尺寸"}
      >
        <img
          src={src}
          alt={alt}
          className={native ? "max-w-none" : "max-h-full max-w-full object-contain"}
        />
      </div>
    </div>
  )
}

/** 滚动位置会话级记忆(P0-5,原则二的降级面:像素态只做缓存不做真相):
 *  key = ogw_scroll:{projectId}:{path},全屏层与侧栏共用(同一文件同一位置);
 *  滚动停 500ms 才落 sessionStorage;restoreTag 变化(换文件/换渲染态/全屏层
 *  开关)后 rAF 一帧恢复 scrollTop(等渲染完);跳转定位期(restore=false)
 *  不恢复,滚到的位置由防抖写回兜底。sessionStorage 读写全兜 try(隐私模式)。 */
function useScrollRemember(key: string | null, restoreTag: string, restore: boolean) {
  const ref = useRef<HTMLDivElement | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const lastTop = useRef(0)

  // 写入:onScroll 防抖 500ms;元素与 key 都在闭包里捕获——换文件后旧计时器
  // 不会把新容器的 scrollTop 串写到旧 key 下
  const onScroll = useCallback(() => {
    const el = ref.current
    if (el == null) return
    lastTop.current = el.scrollTop
    if (key == null) return
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      try {
        sessionStorage.setItem(key, String(el.scrollTop))
      } catch {
        // 隐私模式/配额满:记忆是降级面,失败静默
      }
    }, 500)
  }, [key])

  // 换 key / 卸载:清防抖并把旧容器最后位置立即落盘——全屏层收起时侧栏要接得上
  useEffect(() => {
    return () => {
      window.clearTimeout(timer.current)
      if (key != null && lastTop.current > 0) {
        try {
          sessionStorage.setItem(key, String(lastTop.current))
        } catch {
          // 同上,静默
        }
      }
      lastTop.current = 0
    }
  }, [key])

  // 恢复:restoreTag 变化后 rAF 一帧再写 scrollTop(React 提交先于 rAF,内容已挂)
  useEffect(() => {
    if (key == null || !restore) return
    const raf = requestAnimationFrame(() => {
      const el = ref.current
      if (el == null) return
      let saved: number | null = null
      try {
        const raw = sessionStorage.getItem(key)
        saved = raw == null ? null : Number(raw)
      } catch {
        return
      }
      if (saved != null && Number.isFinite(saved)) el.scrollTop = saved
    })
    return () => cancelAnimationFrame(raf)
  }, [key, restoreTag, restore])

  // 整组透传给滚动容器(展开挂 ref/onScroll)
  return { ref, onScroll }
}

/** 行号化源码渲染(P0-1):每行 div 带 data-line=1-based 行号,行号列
 *  select-none(鼠标拖选不把行号混进引用文本);选中计算(selectionLines)与
 *  跳转高亮(openAt)都以 data-line 为锚(原则二)。跳转高亮行加 bg-primary/10。
 *  性能:P0 直渲染,64KB 截断 ≈ 数千行可扛,实测卡顿再上分块(§7 兜底)。 */
function CodeLines({
  content,
  highlight,
  scrollProps,
}: {
  content: string
  highlight?: number | null
  /** 滚动记忆容器 props(useScrollRemember 整组透传) */
  scrollProps?: { ref?: Ref<HTMLDivElement>; onScroll?: UIEventHandler<HTMLDivElement> }
}) {
  const lines = content.split("\n")
  return (
    <div
      {...scrollProps}
      className="min-h-0 flex-1 overflow-auto font-mono text-[11px] leading-relaxed"
    >
      {lines.map((l, i) => (
        <div
          key={i}
          data-line={i + 1}
          className={cn("flex px-1", highlight === i + 1 && "bg-primary/10")}
        >
          <span className="w-9 shrink-0 select-none pr-2 text-right text-muted-foreground/50">
            {i + 1}
          </span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{l || " "}</span>
        </div>
      ))}
    </div>
  )
}

/** 全屏预览层(两版共用):从文件栏弹出,html/md 认真看的地方——
 *  侧栏 w-72 放不下宽屏大屏(2026-12-04 用户截图实报)。
 *  对话区不被顶掉(Orca split-panes 哲学:产物是旁路,对话是主干,
 *  跑任务时看 HTML 不瞎进度);与终端全屏同款心智。 */
export function FileFullscreenPreview({
  path,
  content,
  viewMode,
  setViewMode,
  diffText,
  diffHunks,
  diffPartial,
  diffLabel,
  projectId,
  highlight,
  onClose,
}: {
  path: string
  content: string
  viewMode: "preview" | "source" | "diff"
  setViewMode: (m: "preview" | "source" | "diff") => void
  diffText?: string | null
  diffHunks?: DiffHunk[] | null
  diffPartial?: boolean
  diffLabel?: string
  /** 滚动记忆的项目归属(key 的一段);缺省不记 */
  projectId?: number
  /** 跳转高亮行(openAt 传入,全屏层与侧栏同享) */
  highlight?: number | null
  onClose: () => void
}) {
  return (
    <div className="anim-fade-up fixed inset-0 z-50 flex flex-col bg-background">
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-muted-foreground" title={path}>
          {path}
        </span>
        {previewKind(path) != null && (
          <div className="flex shrink-0 rounded-full bg-muted p-0.5 text-[11px]">
            {(["preview", "source"] as const).map((m) => (
              <button
                key={m}
                onClick={() => setViewMode(m)}
                className={
                  viewMode === m
                    ? "rounded-full bg-background px-2.5 py-1 font-medium text-foreground shadow-sm"
                    : "rounded-full px-2.5 py-1 text-muted-foreground hover:text-foreground"
                }
              >
                {m === "preview" ? "预览" : "源码"}
              </button>
            ))}
          </div>
        )}
        <button
          onClick={() => setViewMode("diff")}
          className={
            viewMode === "diff"
              ? "shrink-0 rounded-full bg-primary/10 px-2.5 py-1 text-[11px] font-medium text-primary"
              : "shrink-0 rounded-full px-2.5 py-1 text-[11px] text-muted-foreground hover:text-foreground"
          }
          title="该文件的改动(右键进来的显示本轮快照;否则相对 HEAD)"
        >
          Diff
        </button>
        <button
          onClick={onClose}
          className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          title="关闭全屏(回到侧栏)"
        >
          ✕
        </button>
      </div>
      <FilePreviewBody
        path={path}
        content={content}
        viewMode={viewMode}
        diffText={diffText}
        diffHunks={diffHunks}
        diffPartial={diffPartial}
        diffLabel={diffLabel}
        projectId={projectId}
        highlight={highlight}
      />
    </div>
  )
}

/** 预览正文(两版共用):html=沙箱 iframe 渲染 / md=富文本 / 其他文本=源码。
 *  viewMode 切预览↔源码(html/md 专属;其他文本只有源码态)。
 *  iframe 沙箱给 allow-scripts 不给 same-origin:大屏类 HTML 的 JS 能跑,
 *  但拿不到父页面 cookie/storage/引用——srcdoc 内容天然跨源隔离。
 *  源码态走 CodeLines 行号化渲染(引用坐标与跳转的锚);source/md 态滚动
 *  位置会话级记忆(§6),html iframe 与 diff 不记。
 *  各态外包 QuotePopover 选中浮层(§3):挂进本组件即侧栏与全屏层
 *  (FileFullscreenPreview 内也走这里)两处共用;启用面与滚动记忆同款
 *  (diff 态只读视图、html 沙箱选不中,均不启用;编辑态在调用方
 *  textarea 分支外,天然不出现)。 */
export function FilePreviewBody({
  path,
  content,
  viewMode,
  diffText,
  diffHunks,
  diffPartial,
  diffLabel,
  projectId,
  highlight,
  syncTag,
}: {
  path: string
  content: string
  viewMode: "preview" | "source" | "diff"
  diffText?: string | null
  /** 轮快照 diff(每轮更改右键进来):非空时优先于 diffText(git 流) */
  diffHunks?: DiffHunk[] | null
  diffPartial?: boolean
  /** diff 数据来源标注(如「第 3 轮改动」);空 = git 未提交 diff */
  diffLabel?: string
  /** 滚动记忆的项目归属(key = ogw_scroll:{projectId}:{path});缺省不记 */
  projectId?: number
  /** 跳转高亮行(openAt 设置;非空时压制滚动恢复,跳转优先) */
  highlight?: number | null
  /** 触发重恢复的外部信号(如全屏层开合):变一次就从 storage 重恢复一次,
   *  侧栏据此接上全屏层最后看的位置(同一文件同一位置) */
  syncTag?: string | number
}) {
  const kind = previewKind(path)
  // 记忆面:source 态(含非 html/md 的默认态)与 md 预览态;html iframe/diff 不记
  const scrollable = viewMode !== "diff" && !(kind === "html" && viewMode === "preview")
  const scrollKey =
    scrollable && projectId != null ? `ogw_scroll:${projectId}:${path}` : null
  const scroll = useScrollRemember(
    scrollKey,
    `${viewMode}|${syncTag ?? ""}`,
    highlight == null,
  )
  let body: ReactNode
  if (viewMode === "diff") {
    if (diffHunks != null) {
      // 轮快照 diff(右键进来的):分块带行号,来源标注不让用户猜
      body = (
        <div className="flex min-h-0 flex-1 flex-col">
          <p className="px-2 pb-1 pt-1.5 text-[10px] text-muted-foreground">
            {diffLabel || "每轮更改"}
            {diffPartial && " · 部分差异(补丁截断或按入参估算)"}
          </p>
          <HunksDiffView hunks={diffHunks} className="min-h-0 flex-1 pb-2" />
        </div>
      )
    } else if (diffText == null) {
      body = <p className="p-3 text-[11px] text-muted-foreground">diff 载入中…</p>
    } else if (!diffText) {
      body = (
        <div className="p-3 text-[11px] leading-relaxed text-muted-foreground">
          <p>无未提交改动(相对 HEAD 一致或未被 git 追踪)。</p>
          <p className="mt-1">
            服务每轮结束会自动提交,「这轮改了什么」看对话下方「每轮更改」——
            右键(手机长按)文件可在侧栏打开大 diff。
          </p>
        </div>
      )
    } else {
      body = (
        <div className="min-h-0 flex-1 overflow-auto p-1">
          <DiffView diff={diffText} />
        </div>
      )
    }
  } else if (kind === "html" && viewMode === "preview") {
    // 三件套容器(2026-12-06):iframe(注入 inspect 桥)+绘制 overlay+可拖工具条
    body = <HtmlAnnotate path={path} content={content} />
  } else if (kind === "md" && viewMode === "preview") {
    // Orca 同构:文件预览与聊天正文共用 streamdown 渲染器(方案 A),
    // 窄栏字号收紧一档;宽读区(全屏层)由调用侧覆盖 className 放宽。
    // 外层滚动容器接会话级记忆(§6),与源码态共用同 key
    body = (
      <div {...scroll} className="min-h-0 flex-1 overflow-auto">
        <Md text={content} className="p-4 text-[13px] leading-relaxed" />
      </div>
    )
  } else {
    // 源码态(含非 html/md 文件的默认态):CodeLines 行号化渲染
    body = content ? (
      <CodeLines content={content} highlight={highlight} scrollProps={scroll} />
    ) : (
      <p className="p-3 text-[11px] text-muted-foreground">(空文件)</p>
    )
  }
  return (
    <QuotePopover path={path} enabled={scrollable} linesOf={selectionLines}>
      {body}
    </QuotePopover>
  )
}
