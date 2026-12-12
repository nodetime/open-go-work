/** 钉钉接入卡片纯逻辑(tests/dingtalkModel.test.ts 直测):文案、轮询判定、成员 ID 解析、凭证预检。 */

export interface DingtalkRegisterLike {
  state: string
  qr_url: string | null
  error: string
}

export function dingtalkRegisterHint(r: DingtalkRegisterLike): string {
  switch (r.state) {
    case "waiting":
      return r.qr_url
        ? "用钉钉扫一扫并在手机上确认。落地页标题可能显示 OpenClaw 机器人:这是钉钉当前「一键创建」入口的叫法,创建出来的就是可用的机器人应用"
        : "正在生成二维码…"
    case "expired":
      return r.error || "二维码已过期,请重新生成"
    case "failed":
      return `授权没有通过:${r.error || "被拒绝或失败"}`
    case "error":
      return `接入失败:${r.error || "未知错误"}`
    default:
      return ""
  }
}

export function shouldPollDingtalk(state: string): boolean {
  return state === "waiting"
}

const STAFF_ID = /^[A-Za-z0-9_$:.-]{1,64}$/

/** 白名单输入:空白/逗号/换行分隔,去重保序;含钉钉不会用的字符的原样列出,供行内报错。 */
export function parseStaffIds(text: string): { ids: string[]; invalid: string[] } {
  const seen = new Set<string>()
  const ids: string[] = []
  const invalid: string[] = []
  for (const token of text.split(/[\s,,;;]+/)) {
    const t = token.trim()
    if (!t || seen.has(t)) continue
    seen.add(t)
    if (STAFF_ID.test(t)) ids.push(t)
    else invalid.push(t)
  }
  return { ids, invalid }
}

const CLIENT_ID = /^[A-Za-z0-9_-]{6,64}$/
const MIN_SECRET_LENGTH = 8

export interface DingtalkCredentialsDraft {
  clientId: string
  clientSecret: string
}

/** 空串表示通过。粘贴常带空白,先 trim。 */
export function validateDingtalkCredentials(d: DingtalkCredentialsDraft): string {
  if (!CLIENT_ID.test(d.clientId.trim())) {
    return "Client ID 格式不对(在钉钉开发者后台「凭证与基础信息」里复制,形如 dingxxxxxxxx)"
  }
  if (d.clientSecret.trim().length < MIN_SECRET_LENGTH) return "Client Secret 看起来不完整"
  return ""
}
