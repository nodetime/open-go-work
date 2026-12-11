/** 设置页共享逻辑(desktop/mobile 同源,只分皮):
 *  页面 Props 契约、二级页面外壳契约、解绑/退出动作、微信通道文案、
 *  首页实时状态数据口、构建指纹数据口与页脚时间戳;两版 UI 只做渲染,禁止复制逻辑。 */
import { useEffect, useState } from "react"
import { fetchBuildInfo, logout, type BuildInfo, type StatusResponse } from "@/lib/api"
import { fetchProjectTemplates, saveProjectTemplate } from "@/lib/projectsApi"
import { fetchModels, type ModelsResponse } from "@/lib/modelsApi"
import { accountHubStatus, modelHubStatus, type HubDot } from "@/lib/hubStatus"
import type { ModelsTab, SettingsLeaf, SettingsRoute, SettingsSection } from "@/lib/navViews"

declare const __BUILD_TIME__: string

/** 页面 Props 契约:App.tsx 传入,两版共用。 */
export interface SettingsProps {
  status: StatusResponse | null
  onChanged: () => void
  /** App 从路径解析出的落位。不认识的子路径 App 已 replace 回 /settings,这里恒有值 */
  route: SettingsRoute
  /** 设置视图是否在台前(App 的 view === "settings")。首页据此决定何时重拉模型状态:
   *  从二级页切回来、从别的视图切回来,都算「重新露面」 */
  active: boolean
}

/** 单个叶子(首页或某个分区)的渲染契约:index.tsx 的保活循环按叶子逐个喂给桌面/手机皮。 */
export interface SettingsSkinProps {
  leaf: SettingsLeaf
  /** 该叶子当前是否在台前(设置视图激活 且 落位于此) */
  visible: boolean
  status: StatusResponse | null
  onChanged: () => void
  /** 受控标签,仅模型分区读;由网址单向驱动 */
  tab: ModelsTab
  onTabChange: (tab: ModelsTab) => void
}

/** 首页副标题。分区页头用的是各自分区的一句说明(SETTINGS_SECTIONS.blurb)。 */
export const HUB_BLURB = "租户、账号和运行环境,都在这里管。"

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

/** 退出控制台会话:先服务端登出(删 session 行+清 HttpOnly cookie),
 *  再清本地 key 并整页重载。session 模式(P0 多租户)下只清 localStorage
 *  不够——cookie 还在,重载后仍是登录态;2026-11-23 还修过一版只清错键名
 *  的旧账,这次连 cookie 一起收口。 */
export async function signOut() {
  const { sessionLogout } = await import("@/lib/api")
  await sessionLogout()
  location.reload()
}

/** 微信通道状态文案:两版共用。 */
export function wechatCaption(running: boolean): string {
  return running ? "已绑定,机器人在线接单中" : "未绑定或已掉线,需要扫码重新登录"
}

/** 首页实时状态数据口。模型行:每次露面(visible 翻真)重拉一次目录——本地库很快,
 *  刚在模型页停掉网关、回到首页看到的就是新状态;拉回来之前 model 为 null,首页留空。
 *  账号行直接从 App 的 5s 轮询 status 派生,不另起请求。 */
export function useHubStatus(visible: boolean, status: StatusResponse | null): {
  model: HubDot | null
  account: HubDot | null
} {
  const [data, setData] = useState<ModelsResponse | null>(null)
  useEffect(() => {
    if (!visible) return
    let alive = true // 露面期间连切两次,只认最后一次的结果
    fetchModels()
      .then((d) => {
        if (alive) setData(d)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [visible])
  return { model: modelHubStatus(data), account: accountHubStatus(status) }
}

/** 首页哪几行有实时状态:只有模型行与账号行,其余三行恒为 null(留空)。 */
export function hubDotFor(
  key: SettingsSection,
  model: HubDot | null,
  account: HubDot | null,
): HubDot | null {
  if (key === "models") return model
  if (key === "account") return account
  return null
}

/** 构建指纹数据口:首拉一次(报障定位「跑的是哪一版」)。 */
export function useBuildInfo(): BuildInfo | null {
  const [info, setInfo] = useState<BuildInfo | null>(null)
  useEffect(() => {
    fetchBuildInfo().then(setInfo).catch(() => setInfo(null))
  }, [])
  return info
}

/** 项目模板编辑逻辑(2026-12-11 文件化):拉清单/选模板/保存。
 *  {name} 是项目名占位符;保存即生效——之后的新建与刷新都用新模板。 */
export function useProjectTemplates(visible: boolean) {
  const [list, setList] = useState<{ id: string; body: string }[]>([])
  const [current, setCurrent] = useState("")
  const [body, setBody] = useState("")
  const [msg, setMsg] = useState("")
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!visible || list.length) return
    let alive = true
    fetchProjectTemplates()
      .then((r) => {
        if (!alive) return
        setList(r.templates)
        const first = r.templates[0]
        if (first) {
          setCurrent(first.id)
          setBody(first.body)
        }
      })
      .catch(() => alive && setMsg("模板加载失败"))
    return () => {
      alive = false
    }
  }, [visible, list.length])

  function pick(id: string) {
    setCurrent(id)
    setBody(list.find((t) => t.id === id)?.body ?? "")
    setMsg("")
  }

  async function save() {
    if (!current || busy) return
    setBusy(true)
    setMsg("保存中…")
    try {
      const r = await saveProjectTemplate(current, body)
      setMsg(
        r.has_placeholder
          ? `已保存(${new Date().toLocaleTimeString()})`
          : "已保存,但正文缺 {name} 占位符——项目名不会被代入",
      )
      setList((xs) => xs.map((t) => (t.id === current ? { ...t, body } : t)))
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存失败")
    } finally {
      setBusy(false)
    }
  }

  return { list, current, pick, body, setBody, msg, busy, save }
}
