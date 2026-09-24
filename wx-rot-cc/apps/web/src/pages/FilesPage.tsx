import { useCallback, useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import {
  fetchFile,
  fetchFiles,
  mkdir,
  removeEntry,
  saveFile,
  uploadFile,
  type FileContent,
  type FileEntry,
} from "@/lib/filesApi"
import type { Project } from "@/lib/projectsApi"
import { cn } from "@/lib/utils"
import {
  ChevronRight,
  FileText,
  FolderClosed,
  FolderPlus,
  Pencil,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react"

/** 文件:项目工作区管理——浏览/预览/编辑/上传/删除/建目录(写操作锁项目 cwd 内)。 */
export function FilesPage({ projects }: { projects: Project[] }) {
  const [projectId, setProjectId] = useState<number | null>(null)
  const [path, setPath] = useState("")
  const [entries, setEntries] = useState<FileEntry[]>([])
  const [preview, setPreview] = useState<{ path: string; content: FileContent } | null>(null)
  const [editing, setEditing] = useState<string | null>(null) // 编辑中的文件 path
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (projectId == null && projects.length > 0) {
      setProjectId((projects.find((p) => p.current) ?? projects[0]).id)
    }
  }, [projects, projectId])

  const project = projects.find((p) => p.id === projectId) ?? null

  const load = useCallback(() => {
    if (projectId == null) return
    fetchFiles(projectId, path)
      .then(setEntries)
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取目录失败"))
  }, [projectId, path])

  useEffect(load, [load])

  function enter(name: string) {
    setPreview(null)
    setEditing(null)
    setPath(path ? `${path}/${name}` : name)
  }

  function open(name: string) {
    if (projectId == null) return
    const full = path ? `${path}/${name}` : name
    setMsg("")
    fetchFile(projectId, full)
      .then((content) => setPreview({ path: full, content }))
      .catch((e) => setMsg(e instanceof Error ? e.message : "读取失败"))
  }

  function startEdit() {
    if (!preview) return
    setEditing(preview.path)
    setDraft(preview.content.content)
  }

  async function save() {
    if (projectId == null || editing == null) return
    try {
      await saveFile(projectId, editing, draft)
      setEditing(null)
      setPreview({ path: editing, content: { ...preview!.content, content: draft, truncated: false } })
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存失败")
    }
  }

  async function remove(name: string, isDir: boolean) {
    if (projectId == null) return
    const full = path ? `${path}/${name}` : name
    const warn = isDir ? `删除目录「${name}」及其全部内容?` : `删除文件「${name}」?`
    if (!confirm(`${warn}不可恢复。`)) return
    try {
      await removeEntry(projectId, full)
      if (preview?.path === full) setPreview(null)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "删除失败")
    }
  }

  async function doUpload(f: File) {
    if (projectId == null) return
    try {
      await uploadFile(projectId, path, f)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "上传失败")
    }
  }

  function newFolder() {
    if (projectId == null) return
    const name = prompt("新目录名(可含子路径,如 a/b)")
    if (!name) return
    void mkdir(projectId, path ? `${path}/${name}` : name)
      .then(load)
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  function newFile() {
    if (projectId == null) return
    const name = prompt("新文件名(如 notes.md)")
    if (!name) return
    const full = path ? `${path}/${name}` : name
    void saveFile(projectId, full, "")
      .then(() => open(name))
      .then(() => load())
      .catch((e) => setMsg(e instanceof Error ? e.message : "创建失败"))
  }

  const crumbs = path ? path.split("/") : []

  if (projects.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
        还没有项目;先在微信给机器人发一条消息,或到「项目」页新建。
      </div>
    )
  }

  return (
    <div className="flex h-[calc(100dvh-8rem)] gap-6 lg:h-[calc(100dvh-4.5rem)]">
      <aside className="hidden w-52 shrink-0 flex-col border-r border-border pr-4 lg:flex">
        <h2 className="px-2 pb-2 text-xs font-medium text-muted-foreground">项目</h2>
        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto">
          {projects.map((p) => (
            <button
              key={p.id}
              onClick={() => {
                setProjectId(p.id)
                setPath("")
                setPreview(null)
              }}
              className={cn(
                "w-full truncate rounded-md px-3 py-1.5 text-left text-sm transition-colors",
                projectId === p.id
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-foreground/75 hover:bg-muted"
              )}
            >
              {p.name}
            </button>
          ))}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-2 border-b border-border pb-3">
          <h1 className="text-xl font-semibold tracking-tight">文件</h1>
          <span className="text-[11px] text-muted-foreground">
            {project?.name} · CC 的执行目录,写操作锁项目内
          </span>
          <div className="ml-auto flex items-center gap-2">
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
            <Button variant="outline" size="sm" onClick={() => fileInput.current?.click()}>
              <Upload className="size-3.5" /> 上传
            </Button>
            <Button variant="outline" size="sm" onClick={newFolder}>
              <FolderPlus className="size-3.5" /> 目录
            </Button>
            <Button variant="outline" size="sm" onClick={newFile}>
              <FileText className="size-3.5" /> 文件
            </Button>
            <Button variant="outline" size="sm" onClick={load}>
              <RefreshCw className="size-3.5" />
            </Button>
          </div>
        </header>

        {/* 面包屑:根 / a / b,点段回退 */}
        <div className="flex flex-wrap items-center gap-1 py-2 text-[13px]">
          <button
            className="text-muted-foreground transition-colors hover:text-foreground"
            onClick={() => {
              setPath("")
              setPreview(null)
            }}
          >
            根
          </button>
          {crumbs.map((c, i) => (
            <span key={i} className="flex items-center gap-1">
              <ChevronRight className="size-3 text-muted-foreground/50" />
              <button
                className="text-muted-foreground transition-colors hover:text-foreground"
                onClick={() => {
                  setPath(crumbs.slice(0, i + 1).join("/"))
                  setPreview(null)
                }}
              >
                {c}
              </button>
            </span>
          ))}
        </div>

        {msg && <p className="pb-2 text-xs text-destructive">{msg}</p>}

        <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(320px,2fr)_3fr]">
          <div className="min-h-0 overflow-y-auto rounded-md border border-border bg-card">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-border text-[11px] text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">名称</th>
                  <th className="px-4 py-2.5 font-medium">大小</th>
                  <th className="hidden px-4 py-2.5 font-medium sm:table-cell">修改时间</th>
                  <th className="px-4 py-2.5 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {entries.length === 0 && (
                  <tr>
                    <td colSpan={4} className="px-4 py-10 text-center text-muted-foreground">
                      空目录
                    </td>
                  </tr>
                )}
                {entries.map((e) => (
                  <tr key={e.name} className="transition-colors hover:bg-muted/50">
                    <td className="max-w-56 px-4 py-2.5">
                      <button
                        className={cn(
                          "flex items-center gap-1.5 truncate text-left",
                          e.is_dir ? "font-medium" : "text-foreground/85"
                        )}
                        onClick={() => (e.is_dir ? enter(e.name) : open(e.name))}
                      >
                        {e.is_dir ? (
                          <FolderClosed className="size-3.5 shrink-0 text-primary/70" />
                        ) : (
                          <FileText className="size-3.5 shrink-0 text-muted-foreground" />
                        )}
                        <span className="truncate">{e.name}</span>
                      </button>
                    </td>
                    <td className="px-4 py-2.5 text-[12px] tabular-nums text-muted-foreground">
                      {e.is_dir ? "—" : fmtSize(e.size)}
                    </td>
                    <td className="hidden px-4 py-2.5 text-[12px] tabular-nums text-muted-foreground sm:table-cell">
                      {fmtTime(e.mtime)}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        className="text-muted-foreground transition-colors hover:text-destructive"
                        onClick={() => void remove(e.name, e.is_dir)}
                        title="删除"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 预览/编辑面板 */}
          {preview && (
            <div className="min-h-0 overflow-y-auto rounded-md border border-border bg-card p-4">
              <div className="mb-3 flex items-center gap-2">
                <span className="truncate font-mono text-xs text-muted-foreground">
                  {preview.path}
                  {preview.content.truncated && "(前 64KB)"}
                </span>
                <div className="ml-auto flex items-center gap-2">
                  {preview.content.encoding === "text" && !editing && (
                    <Button variant="outline" size="sm" onClick={startEdit}>
                      <Pencil className="size-3" /> 编辑
                    </Button>
                  )}
                  {editing && (
                    <>
                      <Button size="sm" onClick={() => void save()}>
                        保存
                      </Button>
                      <Button variant="outline" size="sm" onClick={() => setEditing(null)}>
                        取消
                      </Button>
                    </>
                  )}
                  <button
                    className="text-muted-foreground transition-colors hover:text-foreground"
                    onClick={() => {
                      setPreview(null)
                      setEditing(null)
                    }}
                  >
                    <X className="size-4" />
                  </button>
                </div>
              </div>
              {editing ? (
                <textarea
                  className="h-[calc(100%-3rem)] w-full resize-none rounded-md border border-input bg-transparent p-3 font-mono text-xs outline-none focus:border-primary/50"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                />
              ) : preview.content.encoding === "image" ? (
                <img
                  src={preview.content.content}
                  alt={preview.path}
                  className="max-h-full max-w-full rounded-md"
                />
              ) : preview.content.encoding === "binary" ? (
                <p className="py-10 text-center text-sm text-muted-foreground">
                  二进制文件({fmtSize(preview.content.size)}),不预览
                </p>
              ) : (
                <pre className="whitespace-pre-wrap break-all font-mono text-xs leading-relaxed">
                  {preview.content.content || "(空文件)"}
                </pre>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function fmtTime(ts: number): string {
  const d = new Date(ts * 1000)
  return `${d.getMonth() + 1}月${d.getDate()}日 ${String(d.getHours()).padStart(2, "0")}:${String(
    d.getMinutes()
  ).padStart(2, "0")}`
}
