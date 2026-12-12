/** IM 页纯逻辑(tests/imModel.test.ts 直测):渠道与会话类型文案、会话标题、筛选与计数、通道一行摘要。 */
import { connectionBadge, type Tone } from "./feishuModel.ts"

export interface ImEndpoint {
  sender: string
  channel: string
  /** p2p | group | "" 未知(飞书会话要等首条消息才知道类型) */
  kind: string
  display_name: string
  project: { id: number; name: string } | null
  last_active: string | null
}

const CHANNEL_LABEL: Record<string, string> = { ilink: "微信", feishu: "飞书", dingtalk: "钉钉" }
const KIND_LABEL: Record<string, string> = { p2p: "单聊", group: "群聊" }
const ID_PREVIEW = 12

export const channelLabel = (channel: string): string => CHANNEL_LABEL[channel] ?? channel
export const kindLabel = (kind: string): string => KIND_LABEL[kind] ?? "会话"

/** 去掉渠道前缀(feishu: / dingtalk:g: / dingtalk:u:)后的裸 ID */
function bareId(sender: string): string {
  return sender.replace(/^(feishu:|dingtalk:[gu]:)/, "")
}

export function endpointTitle(e: ImEndpoint): string {
  const name = e.display_name.trim()
  if (name) return name
  const id = bareId(e.sender)
  return id.length > ID_PREVIEW ? `${id.slice(0, ID_PREVIEW)}…` : id
}

export function projectLabel(e: ImEndpoint): string {
  if (!e.project) return "未指定"
  return e.project.name || `#${e.project.id}`
}

export function filterEndpoints(list: ImEndpoint[], channel: string, query: string): ImEndpoint[] {
  const q = query.trim().toLowerCase()
  return list.filter((e) => {
    if (channel !== "all" && e.channel !== channel) return false
    if (!q) return true
    const haystack = `${endpointTitle(e)} ${projectLabel(e)} ${e.sender}`.toLowerCase()
    return haystack.includes(q)
  })
}

export function channelCounts(list: ImEndpoint[]): Record<string, number> {
  const counts: Record<string, number> = { all: list.length }
  for (const e of list) counts[e.channel] = (counts[e.channel] ?? 0) + 1
  return counts
}

export interface ImChannelConnection {
  bound: boolean
  connection: string
  connection_error: string
}

export interface ChannelSummary {
  key: "ilink" | "feishu" | "dingtalk"
  label: string
  text: string
  tone: Tone
}

/** 三个通道各一行摘要(折叠态用)。飞书/钉钉信息还没取回时如实显示「读取中」,不猜。 */
export function channelSummaries(input: {
  wechatRunning: boolean
  feishu: ImChannelConnection | null
  dingtalk: ImChannelConnection | null
}): ChannelSummary[] {
  const fromInfo = (key: "feishu" | "dingtalk", info: ImChannelConnection | null): ChannelSummary => {
    if (info === null) return { key, label: channelLabel(key), text: "读取中", tone: "muted" }
    const badge = connectionBadge(info.bound, info.connection, info.connection_error)
    return { key, label: channelLabel(key), text: badge.label, tone: badge.tone }
  }
  return [
    {
      key: "ilink",
      label: channelLabel("ilink"),
      text: input.wechatRunning ? "在线" : "未绑定或离线",
      tone: input.wechatRunning ? "ok" : "warn",
    },
    fromInfo("feishu", input.feishu),
    fromInfo("dingtalk", input.dingtalk),
  ]
}
