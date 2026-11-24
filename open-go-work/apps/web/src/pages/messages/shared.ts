/** 消息页共享逻辑(desktop/mobile 同源,只分皮):
 *  方向筛选、流水时间格式化、改备注名、投递回执文案映射;
 *  两版 UI 只做渲染,禁止复制逻辑。 */
import { useState } from "react"
import { renameContact, type Delivery, type MessageRecord, type StatusResponse } from "@/lib/api"

/** 页面入参(App.tsx 注入:状态(统计条数据源,IA 六定稿概览退役并入)+ 消息 + 变更回调)。 */
export interface MessagesPageProps {
  status: StatusResponse | null
  records: MessageRecord[]
  onChanged: () => void
}

/** 行语义:入站(in)/ 出站失败(out-failed)/ 出站正常(out)。 */
export type FlowTone = "in" | "out-failed" | "out"

export function flowTone(m: MessageRecord): FlowTone {
  if (m.direction === "in") return "in"
  return m.status === "failed" ? "out-failed" : "out"
}

/** 流水时间:当天 HH:mm,跨天 M/d HH:mm,窄屏友好。 */
export function fmtFlowTime(iso: string): string {
  const at = new Date(iso)
  const now = new Date()
  const sameDay =
    at.getFullYear() === now.getFullYear() &&
    at.getMonth() === now.getMonth() &&
    at.getDate() === now.getDate()
  const hm = `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`
  return sameDay ? hm : `${at.getMonth() + 1}/${at.getDate()} ${hm}`
}

/** 完整时间(悬停 title 用,零时区歧义的本地全量)。 */
export function fmtFullTime(iso: string): string {
  return new Date(iso).toLocaleString("zh-CN", { hour12: false })
}

/** 方向筛选:"" 全部 / "in" 入站 / "out" 出站;返回过滤后的流水。 */
export function useMessagesFlow(records: MessageRecord[]) {
  const [direction, setDirection] = useState("")
  const list = direction ? records.filter((r) => r.direction === direction) : records
  return { direction, setDirection, list }
}

/** 改备注名:prompt 留空即删除;成功后回调刷新。 */
export async function renameSender(m: MessageRecord, onRenamed: () => void) {
  const name = prompt("备注名(留空删除):", m.sender_name || "")
  if (name === null) return
  await renameContact(m.sender, name.trim())
  onRenamed()
}

/** 通道图标:ilink 微信 / feishu 飞书 / wecom 企微 / 其余兜底。 */
export function deliveryIcon(channel: string): string {
  return channel === "ilink" ? "💬" : channel === "feishu" ? "🔵" : channel === "wecom" ? "🟢" : "📩"
}

/** 回执来源文案。 */
export function deliverySourceText(source: string): string {
  return source === "api_push" ? "API 推送" : source === "ack" ? "回执" : "回复"
}

/** 回执气泡 title:来源 · 时间 · 明细。 */
export function deliveryTitle(d: Delivery): string {
  return `${deliverySourceText(d.source)} · ${d.delivered_at ?? ""}${d.detail ? ` · ${d.detail}` : ""}`
}

/** 回执状态文案。 */
export function deliveryStateText(status: string): string {
  return status === "sent" ? "已送达" : "投递失败"
}
