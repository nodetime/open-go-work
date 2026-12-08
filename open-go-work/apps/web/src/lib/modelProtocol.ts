/** 模型协议 × 模型 ID ⇄ litellm_model 字符串(2026-12-09)。
 *
 *  litellm 的模型字符串是一段带结构的写法,此前让用户整串手填,歧义多:
 *  「anthropic/」是协议还是名字的一部分?responses 该怎么写?
 *  这里把它拆成「协议 + 模型 ID」两个独立输入,由本文件负责拼接与反解。
 *
 *  三种协议互相独立,各有自己的上游接口与请求格式(不是包含关系):
 *    Anthropic Messages      -> anthropic/<id>            上游 /v1/messages
 *    OpenAI Chat Completions -> openai/<id>               上游 /chat/completions
 *    OpenAI Responses        -> openai/responses/<id>     上游 /v1/responses
 *
 *  纯函数、零 React/零依赖;存储格式不变(仍是整串),后端零改动。 */

export type ModelProtocol = "anthropic" | "openai" | "openai-responses"

export interface ProtocolOption {
  value: ModelProtocol
  label: string
  /** 列表标签用的短名(一眼能对上是哪家/哪种协议;全称太长,塞进表格会挤) */
  short: string
  /** 拼进 litellm_model 的前缀(含结尾斜杠) */
  prefix: string
  /** 该协议的上游接口路径,给用户确认「选对了」用 */
  endpoint: string
  /** 需要提醒的限制;空串 = 无 */
  note: string
}

export const PROTOCOLS: readonly ProtocolOption[] = [
  {
    value: "anthropic",
    label: "Anthropic Messages",
    short: "Anthropic",
    prefix: "anthropic/",
    endpoint: "/v1/messages",
    note: "",
  },
  {
    value: "openai",
    label: "OpenAI Chat Completions",
    short: "OpenAI",
    prefix: "openai/",
    endpoint: "/chat/completions",
    note: "",
  },
  {
    value: "openai-responses",
    label: "OpenAI Responses",
    short: "Responses",
    prefix: "openai/responses/",
    endpoint: "/v1/responses",
    note: "较新的接口,需上游厂商明确支持;多数兼容端点只支持上面两种",
  },
]

/** 默认协议:现有模型清一色 Anthropic 兼容端点(智谱/DeepSeek),新增也大概率是它。 */
export const DEFAULT_PROTOCOL: ModelProtocol = "anthropic"

/** 协议 → 选项(查不到给 undefined,调用方自行兜底)。 */
export function protocolOf(value: string | undefined): ProtocolOption | undefined {
  return PROTOCOLS.find((p) => p.value === value)
}

/** 拼接:协议 + 模型 ID → litellm_model。
 *
 *  模型 ID 里自带斜杠是合法的(如 openrouter 的 "vendor/model"、或用户误把
 *  整串填进模型 ID 栏),原样保留;只做去空白。模型 ID 为空返回空串,由
 *  调用方的必填校验拦截。 */
export function joinModel(protocol: ModelProtocol, modelId: string): string {
  const id = modelId.trim()
  if (!id) return ""
  return `${protocolOf(protocol)?.prefix ?? DEFAULT_PROTOCOL_PREFIX}${id}`
}
const DEFAULT_PROTOCOL_PREFIX = "anthropic/"

/** 反解:litellm_model → 协议 + 模型 ID。
 *
 *  按前缀**最长优先**匹配:openai/responses/ 必须先于 openai/ 判断,
 *  否则 "openai/responses/x" 会被拆成 (openai, "responses/x")。
 *
 *  认不出的写法(空串、未知前缀、没有斜杠)一律落到:
 *  协议 = anthropic(默认),模型 ID = 原串——**不丢用户数据**:原串会经
 *  joinModel 原样拼回去可能变化,所以调用方在「未能识别」时应保持原值
 *  不动(见 splitModel 的 recognized 标志)。 */
export function splitModel(litellmModel: string | undefined | null): {
  protocol: ModelProtocol
  modelId: string
  /** true = 前缀是三种已知协议之一 */
  recognized: boolean
} {
  const raw = (litellmModel ?? "").trim()
  // 最长前缀优先
  const sorted = [...PROTOCOLS].sort((a, b) => b.prefix.length - a.prefix.length)
  for (const p of sorted) {
    if (raw.startsWith(p.prefix)) {
      return { protocol: p.value, modelId: raw.slice(p.prefix.length), recognized: true }
    }
  }
  return { protocol: DEFAULT_PROTOCOL, modelId: raw, recognized: false }
}
