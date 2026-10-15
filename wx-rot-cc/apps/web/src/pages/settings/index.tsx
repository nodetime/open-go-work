import { useIsMobile } from "@/hooks/useIsMobile"
import { SettingsDesktop } from "./Desktop"
import { SettingsMobile } from "./Mobile"
import type { SettingsProps } from "./shared"

/** 设置页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 SettingsPage 导出不变。 */
export function SettingsPage(props: SettingsProps) {
  const isMobile = useIsMobile()
  return isMobile ? <SettingsMobile {...props} /> : <SettingsDesktop {...props} />
}
