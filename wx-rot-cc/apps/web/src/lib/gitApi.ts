/** git API 客户端:导入建项目 + 人类 git 操作(状态/差异/提交/放弃/同步)。 */
import { getKey, NeedKeyError } from "@/lib/api"

export interface GitEntry {
  mark: string // M/A/D/R/C/?(同 Cursor SCM 字母语义)
  path: string
}

export interface GitStatus {
  is_repo: boolean
  branch: string
  ahead: number
  behind: number
  entries: GitEntry[]
  nested_root?: string // 非空 = 目录嵌在外层仓库(其忽略区),面板换提示文案
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

/** git 远端导入建项目:检出到 work/p{id};fetch 失败 502 detail 带原因。 */
export function importProject(body: {
  url: string
  name?: string
  branch?: string
}): Promise<{ ok: boolean; project: { id: number; name: string; branch: string } }> {
  return req("api/projects/import", { method: "POST", body: JSON.stringify(body) })
}

export function fetchGitStatus(pid: number): Promise<GitStatus> {
  return req(`api/projects/${pid}/git/status`)
}

/** 单文件 diff(未跟踪文件返回空串,调用方标注「未跟踪」)。 */
export function fetchGitDiff(pid: number, path: string): Promise<{ diff: string }> {
  return req(`api/projects/${pid}/git/diff?path=${encodeURIComponent(path)}`)
}

/** 提交:paths 缺省 = 全部(smart commit,同 Cursor)。 */
export function gitCommit(
  pid: number,
  message: string,
  paths?: string[]
): Promise<{ summary: string }> {
  return req(`api/projects/${pid}/git/commit`, {
    method: "POST",
    body: JSON.stringify({ message, paths: paths ?? [] }),
  })
}

/** 放弃改动:跟踪文件还原 HEAD,未跟踪删除(不可恢复,前端强确认)。 */
export function gitDiscard(pid: number, paths: string[]): Promise<void> {
  return req(`api/projects/${pid}/git/discard`, {
    method: "POST",
    body: JSON.stringify({ paths }),
  })
}

/** push / pull(pull 走 --ff-only)。 */
export function gitSync(pid: number, op: "push" | "pull"): Promise<{ summary: string }> {
  return req(`api/projects/${pid}/git/sync`, {
    method: "POST",
    body: JSON.stringify({ op }),
  })
}
