/** 设置首页「右侧实时状态」的纯映射(IA 七 2026-11-30)。
 *  不 import React(只 import type),tests/hubStatus.test.ts 直测;
 *  首页 desktop/mobile 两版都从这里取文案与灯色,不许一边抄一份。 */
import type { StatusResponse } from "@/lib/api"
import type { ModelsResponse } from "@/lib/modelsApi"

/** 一枚状态灯:dot 是 CSS 颜色(与模型页 gatewayInfo 同一套令牌),text 是给用户看的短语。 */
export interface HubDot {
  dot: string
  text: string
}

const GREEN = "var(--primary)" // 松绿:正常
const AMBER = "var(--accent)" // 琥珀:过渡中
const RED = "var(--destructive)" // 红:故障/离线
const GRAY = "var(--muted-foreground)" // 灰:未启用/未知

/** 首页「模型」行:网关状态 · 模型数。
 *  一个模型都没有时只说「还没有模型」(这时网关状态没意义);
 *  data 未回来返回 null——首页留空,不显示「…」或假数据。 */
export function modelHubStatus(data: ModelsResponse | null): HubDot | null {
  if (data == null) return null
  const n = data.models.length
  if (n === 0) return { dot: GRAY, text: "还没有模型" }
  const state = data.gateway?.state ?? "off"
  const count = `${n} 个`
  switch (state) {
    case "running":
      return { dot: GREEN, text: `网关运行中 · ${count}` }
    case "starting":
      return { dot: AMBER, text: `网关启动中 · ${count}` }
    case "failed":
      return { dot: RED, text: `网关故障 · ${count}` }
    case "off":
      return { dot: GRAY, text: `网关未启用 · ${count}` }
    default:
      // 后端新增了不认识的状态:灰点 + 原样透显,不炸 UI 也不谎报
      return { dot: GRAY, text: `${state} · ${count}` }
  }
}

/** 首页「账号与通道」行:微信在线 / 微信离线。status 未回来返回 null(留空)。 */
export function accountHubStatus(status: StatusResponse | null): HubDot | null {
  if (status == null) return null
  return status.state === "running"
    ? { dot: GREEN, text: "微信在线" }
    : { dot: RED, text: "微信离线" }
}
