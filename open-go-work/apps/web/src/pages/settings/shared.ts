/** 设置页共享逻辑(desktop/mobile 同源,只分皮):
 *  页面 Props 契约、解绑/退出动作、微信通道文案、构建指纹数据口与页脚时间戳;
 *  两版 UI 只做渲染,禁止复制逻辑。 */
import { useEffect, useState } from "react"
import { fetchBuildInfo, logout, type BuildInfo, type StatusResponse } from "@/lib/api"

declare const __BUILD_TIME__: string

/** 页面 Props 契约:App.tsx 传入,两版共用。 */
export interface SettingsProps {
  status: StatusResponse | null
  onChanged: () => void
}

/** 页脚构建时间戳(vite define 注入,单份出口)。 */
export const buildTime: string = __BUILD_TIME__

/** 解绑重登:确认后登出微信通道,清空全部会话。 */
export async function rebind(onChanged: () => void) {
  if (!confirm("解绑当前微信号并清空全部会话?解绑后需重新扫码登录。")) return
  try {
    const r = await logout()
    alert(r.msg + (r.ok ? "\n然后在下方扫码重新绑定。" : ""))
    onChanged()
  } catch {
    alert("解绑请求失败,请重试")
  }
}

/** 退出控制台会话:清凭据并整页重载。
 *  2026-11-23 修复:此前误清 "admin_key",真实键名是 lib/api.ts 的
 *  KEY_STORAGE("open-go-work_key")——退出从未真正清凭据,靠 401 兜底才没穿帮。 */
export function signOut() {
  localStorage.removeItem("open-go-work_key")
  location.reload()
}

/** 微信通道状态文案:两版共用。 */
export function wechatCaption(running: boolean): string {
  return running ? "已绑定,机器人在线接单中" : "未绑定或已掉线,需要扫码重新登录"
}

/** 构建指纹数据口:首拉一次(报障定位「跑的是哪一版」)。 */
export function useBuildInfo(): BuildInfo | null {
  const [info, setInfo] = useState<BuildInfo | null>(null)
  useEffect(() => {
    fetchBuildInfo().then(setInfo).catch(() => setInfo(null))
  }, [])
  return info
}
