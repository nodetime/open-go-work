/** 飞书接入页纯逻辑(tests/feishuModel.test.ts 直测):文案、轮询判定、白名单解析。 */

export type Tone = "ok" | "warn" | "bad" | "muted"
export type GroupScope = "everyone" | "allowlist"

export function connectionBadge(
  bound: boolean,
  connection: string,
  error: string,
): { label: string; tone: Tone } {
  if (!bound) return { label: "未接入", tone: "muted" }
  if (connection === "connected") return { label: "已连接", tone: "ok" }
  if (connection === "connecting") return { label: "连接中", tone: "warn" }
  if (connection === "error") return { label: `连接异常:${error || "未知原因"}`, tone: "bad" }
  return { label: "未连接", tone: "warn" }
}

export interface RegisterLike {
  state: string
  qr_url: string | null
  error: string
}

export function registerHint(r: RegisterLike): string {
  switch (r.state) {
    case "waiting":
      return r.qr_url ? "用飞书扫一扫,在手机上确认创建机器人" : "正在生成二维码…"
    case "expired":
      return r.error || "二维码已过期,请重新生成"
    case "denied":
      return r.error || "你在飞书里拒绝了授权"
    case "error":
      return `接入失败:${r.error || "未知错误"}`
    default:
      return ""
  }
}

export function shouldPoll(state: string): boolean {
  return state === "waiting"
}

export function scopeLabel(scope: GroupScope): string {
  return scope === "everyone" ? "群里所有人" : "仅授权成员"
}

const OPEN_ID = /^ou_[A-Za-z0-9_-]{1,60}$/

/** 白名单输入:空白/逗号/换行分隔,去重保序;不像飞书 open_id 的原样列出,供行内报错。 */
export function parseOpenIds(text: string): { ids: string[]; invalid: string[] } {
  const seen = new Set<string>()
  const ids: string[] = []
  const invalid: string[] = []
  for (const token of text.split(/[\s,,;;]+/)) {
    const t = token.trim()
    if (!t || seen.has(t)) continue
    seen.add(t)
    if (OPEN_ID.test(t)) ids.push(t)
    else invalid.push(t)
  }
  return { ids, invalid }
}

const APP_ID = /^cli_[A-Za-z0-9]{6,60}$/
const MIN_SECRET_LENGTH = 8

/** 「选择已有机器人」的 App ID 输入:空 = 在扫码页自己选;填了就必须是合法 App ID。 */
export function validateTargetAppId(appId: string): string {
  const v = appId.trim()
  if (!v) return ""
  return APP_ID.test(v) ? "" : "App ID 应以 cli_ 开头;不确定就留空,在扫码页里选"
}

export interface CredentialsDraft {
  appId: string
  appSecret: string
  ownerOpenId: string
}

/** 手动填凭证的前端预检(服务端还会再校验并真连一次飞书);返回空串表示通过。粘贴常带空白,先 trim。 */
export function validateCredentials(d: CredentialsDraft): string {
  if (!APP_ID.test(d.appId.trim())) return "App ID 应以 cli_ 开头(在飞书开发者后台「凭证与基础信息」里复制)"
  if (d.appSecret.trim().length < MIN_SECRET_LENGTH) return "App Secret 看起来不完整"
  const owner = d.ownerOpenId.trim()
  if (owner && !OPEN_ID.test(owner)) return "所有者 open_id 应以 ou_ 开头(不确定就留空)"
  return ""
}

export type VoiceState = "ok" | "quota" | "permission" | "other"

export function voiceStatus(state: string): { label: string; tone: Tone; needsSetup: boolean } {
  switch (state) {
    case "ok":
      return { label: "语音识别可用", tone: "ok", needsSetup: false }
    case "quota":
      return { label: "飞书语音识别额度为 0", tone: "bad", needsSetup: true }
    case "permission":
      return { label: "缺少语音识别权限", tone: "warn", needsSetup: true }
    default:
      return { label: "语音识别暂不可用", tone: "bad", needsSetup: true }
  }
}

export interface SttProvider {
  name: string
  baseUrl: string
  model: string
  note: string
}

/** 常见的 OpenAI 兼容语音识别服务示例(模型名与可用额度以服务商文档为准)。 */
export const STT_PROVIDERS: readonly SttProvider[] = [
  { name: "Groq", baseUrl: "https://api.groq.com/openai/v1", model: "whisper-large-v3", note: "Whisper,速度快,有免费额度" },
  { name: "硅基流动", baseUrl: "https://api.siliconflow.cn/v1", model: "FunAudioLLM/SenseVoiceSmall", note: "SenseVoice,中文识别好" },
  { name: "OpenAI", baseUrl: "https://api.openai.com/v1", model: "whisper-1", note: "官方 Whisper,按量计费" },
]

export function sttEnvSnippet(p: SttProvider): string {
  return [
    `OGW_STT_BASE_URL=${p.baseUrl}`,
    `OGW_STT_API_KEY=<你的 key>`,
    `OGW_STT_MODEL=${p.model}`,
  ].join("\n")
}
