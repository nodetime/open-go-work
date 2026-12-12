/** 凭证的环境变量名:输入规整与预检(服务端校验才是权威)。 */

const ENV_KEY = /^[A-Z][A-Z0-9_]{1,63}$/

/** 边输边规整:大写,空格/短横/点变下划线,其余非法字符丢弃,开头的分隔符去掉。
 *  末尾的下划线保留——用户正输到一半(my key 中间的空格不能丢);提交前用 finalizeEnvInput 收尾。 */
export function normalizeEnvInput(raw: string): string {
  return raw
    .toUpperCase()
    .replace(/[\s\-.]+/g, "_")
    .replace(/[^A-Z0-9_]/g, "")
    .replace(/^_+/, "")
}

/** 提交前收尾:去掉首尾下划线(粘贴时带的空白会变成它们)。 */
export function finalizeEnvInput(raw: string): string {
  return normalizeEnvInput(raw).replace(/_+$/, "")
}

/** 空串表示通过。留空 = 由系统生成,所以空也是合法输入。 */
export function validateEnvKey(key: string): string {
  const k = key.trim()
  if (!k) return ""
  if (!/^[A-Z]/.test(k)) {
    return /^[a-z]/.test(k) ? "环境变量名请用大写字母" : "环境变量名要以字母开头"
  }
  if (!ENV_KEY.test(k)) return "环境变量名只能是大写字母、数字、下划线,长度 2~64"
  return ""
}

export interface EnvSuggestion {
  env_key: string
  label: string
  hint: string
}

/** 语音识别(第三方)用到的三个变量:语音识别链路每次调用现取,保存即生效。 */
export const ENV_SUGGESTIONS: readonly EnvSuggestion[] = [
  { env_key: "OGW_STT_BASE_URL", label: "语音识别 地址", hint: "如 https://api.groq.com/openai/v1" },
  { env_key: "OGW_STT_API_KEY", label: "语音识别 key", hint: "服务商给的 API key" },
  { env_key: "OGW_STT_MODEL", label: "语音识别 模型", hint: "如 whisper-large-v3;不填默认 whisper-1" },
]
