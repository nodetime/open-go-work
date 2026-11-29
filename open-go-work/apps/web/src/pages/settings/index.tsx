import { useCallback, useState } from "react"
import { useNavigate } from "react-router-dom"
import { useIsMobile } from "@/hooks/useIsMobile"
import { SETTINGS_SECTIONS, modelsTabPath, settingsLeaf, type ModelsTab, type SettingsLeaf } from "@/lib/navViews"
import { SettingsDesktop } from "./Desktop"
import { SettingsMobile } from "./Mobile"
import type { SettingsProps, SettingsSkinProps } from "./shared"

/** 设置页(IA 七 2026-11-30:一页目录 + 五个二级页面)。
 *  保活在这里:访问过的叶子(首页也算一个)常驻只切 hidden——模型页填了一半的表单
 *  去首页看一眼再回来还在,用量图表不会因为切走再切回而重放动画。
 *  <768px 走 Mobile,否则 Desktop;两版只分皮。对 App.tsx 维持 SettingsPage 这一个导出。 */
export function SettingsPage({ status, onChanged, route, active }: SettingsProps) {
  const isMobile = useIsMobile()
  const navigate = useNavigate()
  const here = settingsLeaf(route)

  // 访问过即保活:集合只增不减。用渲染期对齐 state 而不是 effect——effect 里同步 setState
  // 会先提交一帧没内容的 DOM 再补渲染(lint set-state-in-effect 点名的正是这种写法),
  // 渲染期调整则在本帧内完成,React 丢弃中间那次输出
  const [visited, setVisited] = useState<ReadonlySet<SettingsLeaf>>(() => new Set([here]))
  if (!visited.has(here)) setVisited(new Set(visited).add(here))

  // 标签切换 = replace 回写网址(不刷历史,与本仓库「选中项回写 URL」一致);
  // 标签由 URL 单向驱动,从外面直接打开 /settings/models/usage 也落在用量上
  const onTabChange = useCallback(
    (tab: ModelsTab) => navigate(modelsTabPath(tab), { replace: true }),
    [navigate],
  )

  const skinFor = (leaf: SettingsLeaf): SettingsSkinProps => ({
    leaf,
    visible: active && leaf === here,
    status,
    onChanged,
    tab: route.tab,
    onTabChange,
  })
  const Skin = isMobile ? SettingsMobile : SettingsDesktop

  return (
    <>
      {visited.has("hub") && (
        <div className={here === "hub" ? "block" : "hidden"}>
          <Skin {...skinFor("hub")} />
        </div>
      )}
      {SETTINGS_SECTIONS.filter((s) => visited.has(s.key)).map((s) => (
        <div key={s.key} className={here === s.key ? "block" : "hidden"}>
          <Skin {...skinFor(s.key)} />
        </div>
      ))}
    </>
  )
}
