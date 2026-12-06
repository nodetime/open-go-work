/** 项目工作区文件管理 API 客户端:浏览/读/编辑/上传/删除/建目录/搜索。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface FileEntry {
  name: string
  is_dir: boolean
  size: number
  mtime: number
}

export interface FileContent {
  encoding: string // text | image | binary
  content: string
  truncated: boolean
  size: number
}

export interface FileSearchItem {
  /** 项目相对路径(含目录) */
  path: string
  is_dir: boolean
  size: number
}

export interface FileSearchResponse {
  items: FileSearchItem[]
  /** 命中超上限(还有更多) */
  truncated: boolean
  /** 目录树没走完(「无结果」不可信) */
  partial: boolean
}

export interface GrepHit {
  path: string
  /** 1-based 行号(openAt 跳转直接可用) */
  line: number
  text: string
}

export interface GrepResponse {
  hits: GrepHit[]
  truncated: boolean
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

async function send(url: string, method: string, body?: unknown): Promise<void> {
  const res = await fetch(url, {
    method,
    headers: {
      "X-Admin-Key": getKey(),
      ...(body != null ? { "Content-Type": "application/json" } : {}),
    },
    body: body != null ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 目录列表(一层):目录在前、名称排序;path 为相对当前目录,空 = 根。 */
export function fetchFiles(projectId: number, path: string): Promise<FileEntry[]> {
  const q = path ? `?path=${encodeURIComponent(path)}` : ""
  return getJson<FileEntry[]>(`/api/projects/${projectId}/files${q}`)
}

/** 读文件:text(64KB 截断)/ image(data URL)/ binary(只标识)。 */
export function fetchFile(projectId: number, path: string): Promise<FileContent> {
  return getJson<FileContent>(
    `/api/projects/${projectId}/file?path=${encodeURIComponent(path)}`
  )
}

/** 编辑保存:父目录自动建;越界 404。 */
export function saveFile(projectId: number, path: string, content: string): Promise<void> {
  return send(`/api/projects/${projectId}/file`, "PUT", { path, content })
}

/** 上传到 path 目录(空 = 根),同名覆盖,20MB 上限。 */
export async function uploadFile(
  projectId: number,
  path: string,
  file: globalThis.File
): Promise<void> {
  const form = new FormData()
  form.append("path", path)
  form.append("file", file)
  const res = await fetch(`/api/projects/${projectId}/upload`, {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
    body: form,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 新建目录(parents 语义)。 */
export function mkdir(projectId: number, path: string): Promise<void> {
  return send(`/api/projects/${projectId}/mkdir`, "POST", { path })
}

/** 删除:目录递归删(前端强确认);项目根不可删。 */
export function removeEntry(projectId: number, path: string): Promise<void> {
  return send(`/api/projects/${projectId}/entry?path=${encodeURIComponent(path)}`, "DELETE")
}

/** 按文件名递归搜索(快链路:打字即走,零文件 IO;学 Orca #56404)。 */
export function fetchFileSearch(projectId: number, q: string): Promise<FileSearchResponse> {
  return getJson<FileSearchResponse>(
    `/api/projects/${projectId}/file-search?q=${encodeURIComponent(q)}`
  )
}

/** 全文搜索(慢链路:显式触发——Enter 才调;命中带行号)。 */
export function fetchFileGrep(projectId: number, q: string): Promise<GrepResponse> {
  return getJson<GrepResponse>(
    `/api/projects/${projectId}/file-grep?q=${encodeURIComponent(q)}`
  )
}


// ---------------- 插件维度(packs/<name>):与项目版同一能力,root 锁插件内 ----------------

/** 插件目录列表(一层);技能/指令/专家等全部文件可见。 */
export function fetchPackFiles(name: string, path: string): Promise<FileEntry[]> {
  const q = path ? `?path=${encodeURIComponent(path)}` : ""
  return getJson<FileEntry[]>(`/api/packs/${encodeURIComponent(name)}/files${q}`)
}

/** 读插件文件(文本 64KB 截断 / 图片 data URL / 二进制只标识)。 */
export function fetchPackFile(name: string, path: string): Promise<FileContent> {
  return getJson<FileContent>(
    `/api/packs/${encodeURIComponent(name)}/file?path=${encodeURIComponent(path)}`
  )
}

/** 编辑插件文件(SKILL.md / 指令 / 专家定义可在线改)。 */
export function savePackFile(name: string, path: string, content: string): Promise<void> {
  return send(`/api/packs/${encodeURIComponent(name)}/file`, "PUT", { path, content })
}

/** 上传资产到插件目录(同名覆盖,20MB 上限)。 */
export async function uploadPackFile(
  name: string, path: string, file: globalThis.File
): Promise<void> {
  const form = new FormData()
  form.append("path", path)
  form.append("file", file)
  const res = await fetch(`/api/packs/${encodeURIComponent(name)}/upload`, {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
    body: form,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 插件内建目录。 */
export function mkdirPack(name: string, path: string): Promise<void> {
  return send(`/api/packs/${encodeURIComponent(name)}/mkdir`, "POST", { path })
}

/** 删除插件内文件/目录(递归,前端强确认)。 */
export function removePackEntry(name: string, path: string): Promise<void> {
  return send(
    `/api/packs/${encodeURIComponent(name)}/entry?path=${encodeURIComponent(path)}`, "DELETE"
  )
}

/** 插件目录按文件名搜索(root 锁插件内)。 */
export function fetchPackFileSearch(name: string, q: string): Promise<FileSearchResponse> {
  return getJson<FileSearchResponse>(
    `/api/packs/${encodeURIComponent(name)}/file-search?q=${encodeURIComponent(q)}`
  )
}

/** 插件目录全文搜索(root 锁插件内)。 */
export function fetchPackFileGrep(name: string, q: string): Promise<GrepResponse> {
  return getJson<GrepResponse>(
    `/api/packs/${encodeURIComponent(name)}/file-grep?q=${encodeURIComponent(q)}`
  )
}
