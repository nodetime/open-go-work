/** 自定义凭证测活配置:前端预检与常用预设(服务端会再校验,并做 SSRF 防护)。 */

export type ProbeAuth = "bearer" | "header" | "query" | "cookie"
export type ProbeMethod = "GET" | "POST"

export interface ProbeConfig {
  url: string
  method: ProbeMethod
  auth: ProbeAuth
  auth_name: string
}

export const AUTH_LABEL: Record<ProbeAuth, string> = {
  bearer: "Authorization: Bearer <值>",
  header: "自定义请求头",
  query: "URL 参数",
  cookie: "Cookie",
}

export function emptyProbe(): ProbeConfig {
  return { url: "", method: "GET", auth: "bearer", auth_name: "" }
}

const AUTH_NAME = /^[A-Za-z0-9_-]{1,40}$/

/** 空串表示通过。url 为空 = 不配置测活,同样通过。 */
export function validateProbeDraft(d: ProbeConfig): string {
  const url = d.url.trim()
  if (!url) return ""
  if (!url.startsWith("https://")) return "测试地址必须以 https:// 开头"
  if (d.auth !== "bearer" && !AUTH_NAME.test(d.auth_name.trim())) {
    return "请填写请求头/参数/Cookie 的名字(字母数字、下划线、短横)"
  }
  return ""
}

/** 提交用的载荷:url 为空返回 null(不配置测活);bearer 不带名字。 */
export function toProbePayload(d: ProbeConfig): ProbeConfig | null {
  const url = d.url.trim()
  if (!url) return null
  return {
    url,
    method: d.method,
    auth: d.auth,
    auth_name: d.auth === "bearer" ? "" : d.auth_name.trim(),
  }
}

export interface ProbePreset {
  name: string
  probe: ProbeConfig
}

const bearerGet = (url: string): ProbeConfig => ({ url, method: "GET", auth: "bearer", auth_name: "" })

/** 常见 API 的「列模型」接口:鉴权通过即 200,密钥错误即 401,最适合当测活。 */
export const PROBE_PRESETS: readonly ProbePreset[] = [
  { name: "Groq", probe: bearerGet("https://api.groq.com/openai/v1/models") },
  { name: "硅基流动", probe: bearerGet("https://api.siliconflow.cn/v1/models") },
  { name: "OpenAI", probe: bearerGet("https://api.openai.com/v1/models") },
]
