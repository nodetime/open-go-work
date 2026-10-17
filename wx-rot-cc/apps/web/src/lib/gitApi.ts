/** git API 客户端:导入建项目 + 人类 git 操作(状态/差异/提交/放弃/同步)。
 * repo 参数:空 = 项目根;否则相对项目根的仓库路径(如 repos/demo-app)。 */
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

export interface GitRepo {
  path: string // "" = 项目根本身;否则相对项目根
  name: string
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

/** 非空参数拼 query;全空返回 ""(不带 ?)。 */
function qs(params: Record<string, string | undefined>): string {
  const q = Object.entries(params)
    .filter(([, v]) => v)
    .map(([k, v]) => `${k}=${encodeURIComponent(v!)}`)
    .join("&")
  return q ? `?${q}` : ""
}

/** git 远端导入建项目:检出到 work/p{id};fetch 失败 502 detail 带原因。 */
export function importProject(body: {
  url: string
  name?: string
  branch?: string
}): Promise<{ ok: boolean; project: { id: number; name: string; branch: string } }> {
  return req("/api/projects/import", { method: "POST", body: JSON.stringify(body) })
}

/** 可选仓库清单:项目根(若是仓库)+ repos/ 直属工作树。 */
export function fetchGitRepos(pid: number): Promise<{ repos: GitRepo[] }> {
  return req(`/api/projects/${pid}/git/repos`)
}

export function fetchGitStatus(pid: number, repo = ""): Promise<GitStatus> {
  return req(`/api/projects/${pid}/git/status${qs({ repo })}`)
}

/** 单文件 diff(未跟踪文件返回空串,调用方标注「未跟踪」)。 */
export function fetchGitDiff(pid: number, path: string, repo = ""): Promise<{ diff: string }> {
  return req(`/api/projects/${pid}/git/diff${qs({ path, repo })}`)
}

/** 提交:paths 缺省 = 全部(smart commit,同 Cursor)。 */
export function gitCommit(
  pid: number,
  message: string,
  paths?: string[],
  repo = ""
): Promise<{ summary: string }> {
  return req(`/api/projects/${pid}/git/commit${qs({ repo })}`, {
    method: "POST",
    body: JSON.stringify({ message, paths: paths ?? [] }),
  })
}

/** 放弃改动:跟踪文件还原 HEAD,未跟踪删除(不可恢复,前端强确认)。 */
export function gitDiscard(pid: number, paths: string[], repo = ""): Promise<void> {
  return req(`/api/projects/${pid}/git/discard${qs({ repo })}`, {
    method: "POST",
    body: JSON.stringify({ paths }),
  })
}

/** push / pull(pull 走 --ff-only)。 */
export function gitSync(
  pid: number,
  op: "push" | "pull",
  repo = ""
): Promise<{ summary: string }> {
  return req(`/api/projects/${pid}/git/sync${qs({ repo })}`, {
    method: "POST",
    body: JSON.stringify({ op }),
  })
}
