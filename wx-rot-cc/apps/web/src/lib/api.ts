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
}

export class NeedKeyError extends Error {
  constructor() {
    super("需要管理密钥")
  }
}

const KEY_STORAGE = "wxrot_key"

export function getKey(): string {
  return localStorage.getItem(KEY_STORAGE) ?? ""
}

export function setKey(key: string): void {
  localStorage.setItem(KEY_STORAGE, key)
}

/** 账号密码登录,成功后保存发放的 key。 */
export async function login(username: string, password: string): Promise<void> {
  const res = await fetch("api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ username, password }),
  })
  if (res.status === 401) throw new Error("账号或密码错误")
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const data = (await res.json()) as { ok: boolean; key: string }
  setKey(data.key)
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

export function fetchStatus(): Promise<StatusResponse> {
  return getJson<StatusResponse>("api/status")
}

export function fetchMessages(direction?: string): Promise<MessageRecord[]> {
  const q = direction ? `&direction=${direction}` : ""
  return getJson<MessageRecord[]>(`api/messages?limit=60${q}`)
}

/** 设置发送者备注名(空串=删除备注)。 */
export async function renameContact(sender: string, name: string): Promise<void> {
  const res = await fetch(
    `api/contacts?sender=${encodeURIComponent(sender)}&name=${encodeURIComponent(name)}`,
    { method: "POST", headers: { "X-Admin-Key": getKey() } }
  )
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 换绑:解绑当前微信号并清空会话;成功后引导到 /login 重新扫码。 */
export async function logout(): Promise<{ ok: boolean; msg: string }> {
  const res = await fetch("api/logout", {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  return (await res.json()) as { ok: boolean; msg: string }
}

/** 启动扫码登录流程(未绑定/换绑后调用)。 */
export async function startLogin(): Promise<{ ok: boolean; msg: string }> {
  const res = await fetch("api/login/start", {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  return (await res.json()) as { ok: boolean; msg: string }
}

export interface Subscription {
  code: string
  sender: string | null
  display_name: string
  state: "pending" | "active"
  created_at: string
  bound_at: string
}

export function fetchSubscriptions(): Promise<Subscription[]> {
  return getJson<Subscription[]>("api/subscriptions")
}

/** 生成订阅邀请,返回口令与订阅页链接。 */
export async function createSubscribe(): Promise<{ code: string; url: string }> {
  const res = await fetch("api/subscribe/create", {
    method: "POST",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as { code: string; url: string }
}

export async function fetchBotQrcode(): Promise<string> {
  const r = await getJson<{ value: string }>("api/settings/bot_qrcode")
  return r.value
}

export async function saveBotQrcode(value: string): Promise<void> {
  const res = await fetch(
    `api/settings/bot_qrcode?value=${encodeURIComponent(value)}`,
    { method: "PUT", headers: { "X-Admin-Key": getKey() } }
  )
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}
