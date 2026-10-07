import { useCallback, useEffect, useRef, useState } from "react"
import type { FileContent, FileEntry } from "@/lib/filesApi"
import { GitPane } from "@/pages/GitPane"
import { cn } from "@/lib/utils"
import {
  ArrowLeft,
  ChevronRight,
  FileText,
  FilePlus2,
  FolderClosed,
  FolderPlus,
  Pencil,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react"

/** 文件栏(Codex 风):数据源注入(项目工作区 / 插件目录同一套 UI)。
 *
 * 双形态:桌面(lg+)右侧窄侧边栏;手机全屏覆盖(带关闭,弹出即用)。
 * 浏览态 = 面包屑 + 目录列表,预览态 = 文件内容(文本可编辑/图片直显)。
 */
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

export function FilePanel({
  source,
  onClose,
}: {
  source: FileSource | null
  onClose?: () => void
}) {
  const [path, setPath] = useState("")
  const [tab, setTab] = useState<"files" | "git">("files")
  const [entries, setEntries] = useState<FileEntry[]>([])
  const [preview, setPreview] = useState<{ path: string; content: FileContent } | null>(null)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)

  const load = useCallback(() => {
    if (source == null) return
    source.files(path)
      .then(setEntries)
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取目录失败"))
  }, [source, path])

  useEffect(load, [load])

  const full = (name: string) => (path ? `${path}/${name}` : name)

  function open(name: string) {
    if (source == null) return
    setMsg("")
    source.file(full(name))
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
    void source.mkdir(full(name))
      .then(load)
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  function newFile() {
    if (source?.save == null) return
    const name = prompt("新文件名(如 notes.md)")
    if (!name) return
    void source.save(full(name), "")
      .then(() => open(name))
      .then(() => load())
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  const crumbs = path ? path.split("/") : []

  return (
    <aside
      className={cn(
        // 手机:全屏覆盖层;桌面:右侧窄侧栏
        "fixed inset-0 z-40 flex flex-col bg-background p-4 pt-[calc(1rem+env(safe-area-inset-top))]",
        "lg:static lg:z-auto lg:w-72 lg:shrink-0 lg:border-l lg:border-border lg:bg-transparent lg:p-0 lg:pl-3 lg:pt-0"
      )}
    >
      <input
        ref={fileInput}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void doUpload(f)
          e.target.value = ""
        }}
      />
      {/* tab 条(Codex 风):文件 [+ 仓库] + 收起;仓库 tab 只在项目工作区出 */}
      <div className="flex items-center gap-1 border-b border-border pb-1 text-[11px]">
        <button
          onClick={() => setTab("files")}
          className={cn(
            "rounded-sm px-2 py-1 transition-colors",
            tab === "files"
              ? "font-medium text-foreground"
              : "text-muted-foreground hover:text-foreground"
          )}
        >
          文件
        </button>
        {source?.projectId != null && (
          <button
            onClick={() => setTab("git")}
            className={cn(
              "rounded-sm px-2 py-1 transition-colors",
              tab === "git"
                ? "font-medium text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            仓库
          </button>
        )}
        {onClose && (
          <button
            title="收起"
            onClick={onClose}
            className="ml-auto rounded p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-3" />
          </button>
        )}
      </div>
      {tab === "git" && source?.projectId != null ? (
        <GitPane projectId={source.projectId} onMsg={setMsg} />
      ) : (
      <>
      {/* 工具行:面包屑 + 增改图标 */}
      <div className="flex items-center gap-0.5 px-1 py-1.5">
        {preview ? (
          <button
            className="flex items-center gap-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
            onClick={() => setPreview(null)}
          >
            <ArrowLeft className="size-3" /> 返回
          </button>
        ) : (
          <div className="scrollbar-none flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[11px]">
            <button
              className="shrink-0 text-muted-foreground hover:text-foreground"
              onClick={() => setPath("")}
            >
              根
            </button>
            {crumbs.map((c, i) => (
              <span key={i} className="flex shrink-0 items-center">
                <ChevronRight className="size-2.5 text-muted-foreground/50" />
                <button
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => setPath(crumbs.slice(0, i + 1).join("/"))}
                >
                  {c}
                </button>
              </span>
            ))}
          </div>
        )}
        <div className={cn("flex items-center gap-0.5", !preview && "ml-auto")}>
          {!preview && (
            <>
              {source?.upload != null && (
                <IconBtn title="上传" onClick={() => fileInput.current?.click()}>
                  <Upload className="size-3" />
                </IconBtn>
              )}
              {source?.mkdir != null && (
              <IconBtn title="新建目录" onClick={newFolder}>
                <FolderPlus className="size-3" />
              </IconBtn>
              )}
              <IconBtn title="新建文件" onClick={newFile}>
                <FilePlus2 className="size-3" />
              </IconBtn>
              <IconBtn title="刷新" onClick={load}>
                <RefreshCw className="size-3" />
              </IconBtn>
            </>
          )}
        </div>
      </div>

      {preview ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex items-center gap-1 px-2 py-1.5">
            <span
              className="truncate font-mono text-[11px] text-muted-foreground"
              title={preview.path}
            >
              {preview.path}
              {preview.content.truncated && "(前64KB)"}
            </span>
            <div className="ml-auto flex items-center gap-1">
              {preview.content.encoding === "text" &&
                (editing ? (
                  <>
                    <IconBtn title="保存" onClick={() => void save()}>
                      <Pencil className="size-3 text-primary" />
                    </IconBtn>
                    <button
                      className="text-[11px] text-muted-foreground hover:text-foreground"
                      onClick={() => setEditing(false)}
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <IconBtn title="编辑" onClick={() => {
                    setDraft(preview.content.content)
                    setEditing(true)
                  }}>
                    <Pencil className="size-3" />
                  </IconBtn>
                ))}
              <IconBtn title="删除" onClick={() => void remove(preview.path.split("/").pop()!, false)}>
                <Trash2 className="size-3" />
              </IconBtn>
            </div>
          </div>
          {editing ? (
            <textarea
              className="min-h-0 flex-1 resize-none rounded-md border border-input bg-transparent p-2 font-mono text-[11px] outline-none focus:border-primary/50"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          ) : preview.content.encoding === "image" ? (
            <div className="min-h-0 flex-1 overflow-auto p-2">
              <img src={preview.content.content} alt={preview.path} className="max-w-full rounded-md" />
            </div>
          ) : preview.content.encoding === "binary" ? (
            <p className="px-2 py-6 text-center text-[11px] text-muted-foreground">
              二进制({fmtSize(preview.content.size)}),不预览
            </p>
          ) : (
            <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-all p-2 font-mono text-[11px] leading-relaxed">
              {preview.content.content || "(空文件)"}
            </pre>
          )}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto py-1">
          {entries.length === 0 && (
            <p className="px-3 py-6 text-center text-[11px] text-muted-foreground">空目录</p>
          )}
          {entries.map((e) => (
            <div
              key={e.name}
              className="group flex items-center gap-1.5 rounded-sm px-2 py-1 hover:bg-muted/50"
            >
              <button
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                onClick={() => (e.is_dir ? setPath(full(e.name)) : open(e.name))}
              >
                {e.is_dir ? (
                  <FolderClosed className="size-3.5 shrink-0 text-primary/70" />
                ) : (
                  <FileText className="size-3.5 shrink-0 text-muted-foreground" />
                )}
                <span className={cn("truncate text-xs", e.is_dir && "font-medium")}>
                  {e.name}
                </span>
              </button>
              <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/70 group-hover:hidden">
                {e.is_dir ? "" : fmtSize(e.size)}
              </span>
              <button
                className="hidden shrink-0 text-muted-foreground hover:text-destructive group-hover:block"
                title="删除"
                onClick={() => void remove(e.name, e.is_dir)}
              >
                <Trash2 className="size-3" />
              </button>
            </div>
          ))}
        </div>
      )}
      </>
      )}
      {/* 分支外共用:文件/仓库两 tab 的反馈都走这里(仓库 tab 的提交/推送回执) */}
      {msg && (
        <p className={cn("px-2 pb-1 text-[11px]", msg.startsWith("已") ? "text-muted-foreground" : "text-destructive")}>
          {msg}
        </p>
      )}
    </aside>
  )
}

function IconBtn({
  title,
  onClick,
  children,
}: {
  title: string
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      title={title}
      onClick={onClick}
      className="rounded p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
    >
      {children}
    </button>
  )
}

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
