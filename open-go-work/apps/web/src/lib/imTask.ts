/** 执行指示行的 IM 任务来源:后端在途快照带 channel,这里把它翻译成人话。 */

export interface ImTask {
  text: string
  /** ilink = 微信,feishu = 飞书,dingtalk = 钉钉;旧后端不带,按微信处理(当时只有微信) */
  channel?: string
}

const CHANNEL_LABEL: Record<string, string> = { ilink: "微信", feishu: "飞书", dingtalk: "钉钉" }
const LEGACY_DEFAULT = "微信"
const UNKNOWN_CHANNEL = "IM"

export function channelLabel(channel: string | undefined): string {
  if (channel === undefined) return LEGACY_DEFAULT
  return CHANNEL_LABEL[channel] ?? UNKNOWN_CHANNEL
}

export function imTaskText(task: ImTask): string {
  return `${channelLabel(task.channel)}任务:${task.text}`
}

/** 取第一条有摘要的在途任务(与旧逻辑一致),并保留它的渠道。 */
export function pickImTask(running: ImTask[] | undefined): ImTask | null {
  const hit = running?.find((x) => x.text)
  return hit ? { text: hit.text, channel: hit.channel } : null
}
