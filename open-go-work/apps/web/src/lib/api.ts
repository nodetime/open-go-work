/** API 客户端:类型、admin key 管理、fetch 封装(相对路径,兼容子路径部署)。 */

export interface StatusResponse {
  state: string
  logged_in: boolean
  qrcode_url: string | null
  last_error: string | null
  last_message_at: number | null
  stats: { received: number; replied: number; failed: number }
  queue_size: number
  uptime_sec: number
}

export interface Delivery {
  channel: string // ilink / feishu / wecom / dingtalk
  status: string // sent / failed
  detail: string
  source: string // reply | ack | api_push
  delivered_at: string | null
}

export interface MessageRecord {
  record_id: number
  direction: "in" | "out"
  sender: string
  sender_name: string
  text: string
  status: string
  duration_sec: number
  detail: string
  in_reply_to: number | null
  created_at: string | null
  deliveries: Delivery[] // 出站的 IM 投递回执;空 = 没走 IM(如纯 Web 回复)
}

export class NeedKeyError extends Error {
  constructor() {
    super("需要管理密钥")
  }
}

const KEY_STORAGE = "open-go-work_key"

export function getKey(): string {
  return localStorage.getItem(KEY_STORAGE) ?? ""
}

export function setKey(key: string): void {
  localStorage.setItem(KEY_STORAGE, key)
}

/** 账号密码登录(多租户 P0):HttpOnly cookie 会话,前端不再持有 key
 *  (BFF;e020 起校验 users 表,旧 settings 单管理员已播种成 superadmin)。 */
export async function login(username: string, password: string): Promise<void> {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  })
  if (res.status === 401) throw new Error("用户名或密码不正确")
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  setKey("") // 清旧 key 残留(cookie 生效后不再依赖)
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) {
    setKey("") // 坏/过期 key 自动清掉,让 KeyGate 重新登录,避免死循环
    throw new NeedKeyError()
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

export function fetchStatus(): Promise<StatusResponse> {
  return getJson<StatusResponse>("/api/status")
}

export function fetchMessages(
  direction?: string,
  projectId?: number
): Promise<MessageRecord[]> {
  const q =
    (direction ? `&direction=${direction}` : "") +
    (projectId != null ? `&project_id=${projectId}` : "")
  return getJson<MessageRecord[]>(`/api/messages?limit=60${q}`)
}

/** 设置发送者备注名(空串=删除备注)。 */
export async function renameContact(sender: string, name: string): Promise<void> {
  const res = await fetch(
    `/api/contacts?sender=${encodeURIComponent(sender)}&name=${encodeURIComponent(name)}`,
    { method: "POST", headers: { "X-Admin-Key": getKey() } }
  )
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 控制台会话登出(P0 多租户):服务端删 session 行 + 清 cookie。
 *  必须等服务端成功再重载——只清 localStorage 的话 HttpOnly cookie
 *  还在,重载后仍是登录态(退出登录=没退)。 */
export async function sessionLogout(): Promise<void> {
  try {
    await fetch("/api/auth/logout", { method: "POST" })
  } catch { /* 网络失败也继续本地清理:cookie 到期自灭 */ }
  setKey("")
}

/** 换绑:解绑当前微信号并清空会话;成功后引导到 /login 重新扫码。 */
export async function logout(): Promise<{ ok: boolean; msg: string }> {
  const res = await fetch("/api/logout", {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  return (await res.json()) as { ok: boolean; msg: string }
}

/** 启动扫码登录流程(未绑定/换绑后调用)。 */
export async function startLogin(): Promise<{ ok: boolean; msg: string }> {
  const res = await fetch("/api/login/start", {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  return (await res.json()) as { ok: boolean; msg: string }
}

// ---------------------------------------------------------------- CC 运行时版本
export interface CCVersionStatus {
  current: string
  latest: string
  busy: boolean
  last: {
    action: string
    from: string
    to: string
    result: string // ok / failed / skipped
    error: string
    at: string
    rollback?: { result: string; to: string; error: string }
  } | null
}

/** 当前/最新版本与操作状态;探测失败的字段为空串。 */
export async function ccVersionStatus(): Promise<CCVersionStatus> {
  const res = await fetch("/api/cc/version", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as CCVersionStatus
}

/** 可安装版本(新 → 旧):升级/回退下拉源。 */
export interface CcInterpret {
  version: string
  raw: string
  report: string
  error: string
}

export async function ccChangelogInterpret(version: string): Promise<CcInterpret> {
  const res = await fetch(`/api/cc/changelog-interpret?version=${encodeURIComponent(version)}`,
    { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
  return (await res.json()) as CcInterpret
}

export async function ccVersions(): Promise<string[]> {
  const res = await fetch("/api/cc/versions", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return ((await res.json()) as { versions: string[] }).versions
}

/** 后台安装指定版本(空 = 最新);装→验→败则自动回退。 */
export async function ccInstall(version?: string): Promise<{ ok: boolean; msg: string }> {
  const res = await fetch("/api/cc/install", {
    method: "POST",
    headers: { "X-Admin-Key": getKey(), "Content-Type": "application/json" },
    body: JSON.stringify({ version: version ?? null }),
  })
  if (res.status === 401) throw new NeedKeyError()
  const d = (await res.json().catch(() => null)) as { msg?: string } | null
  if (!res.ok) throw new Error(d?.msg ?? `HTTP ${res.status}`)
  return d as { ok: boolean; msg: string }
}

// ---------------------------------------------------------------- 构建指纹
export interface BuildInfo {
  commit: string
  branch: string
  committed_at: string
  dirty: string
}

/** 后端 git 指纹(commit/分支/时间):定位「跑的是哪一版」。 */
/** 通用请求助手:带 key/JSON 体/401 语义(各端点包装函数的底座)。 */
export async function req<T>(
  method: string,
  url: string,
  body?: unknown,
): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: {
      "X-Admin-Key": getKey(),
      ...(body != null ? { "Content-Type": "application/json" } : {}),
    },
    body: body != null ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) throw new NeedKeyError()
  const d = (await res.json().catch(() => null)) as (T & { msg?: string }) | null
  if (!res.ok) throw new Error(d?.msg ?? `HTTP ${res.status}`)
  return d as T
}

export async function fetchBuildInfo(): Promise<BuildInfo> {
  const res = await fetch("/api/build", { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as BuildInfo
}

// ---------------------------------------------------------------- OSS 能力
export interface OssStatus {
  deps: { cli: boolean; cli_path: string; oss2: string }
  config: {
    configured: boolean
    key_id: string
    bucket: string
    endpoint: string
    managed: boolean
  }
  installing: boolean
  last_test: { ok: boolean; url: string; at: string; detail: string } | null
  last_install: { ok: boolean; at: string; detail: string } | null
}

export interface OssConfig {
  access_key_id: string
  secret: string
  bucket: string
  endpoint: string
}

export const ossStatus = () => req<OssStatus>("GET", "/api/oss/status")
export const ossSave = (body: OssConfig) => req<{ ok: boolean }>("POST", "/api/oss/config", body)
export const ossInstall = () => req<{ ok: boolean; msg: string }>("POST", "/api/oss/install")
export const ossTest = () => req<{ ok: boolean; url: string; detail: string }>("POST", "/api/oss/test")
