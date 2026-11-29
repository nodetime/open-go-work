import { useIsMobile } from "@/hooks/useIsMobile"
import { ModelsDesktop } from "./Desktop"
import { ModelsMobile } from "./Mobile"
import type { ModelsPageProps } from "./shared"

/** 模型页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮。
 *  IA 七(2026-11-30):设置二级页嵌入时传 breadcrumb/tab/onTabChange(见 ModelsPageProps)。 */
export function ModelsPage({ onChanged, breadcrumb, tab, onTabChange }: ModelsPageProps) {
  const isMobile = useIsMobile()
  return isMobile ? (
    <ModelsMobile onChanged={onChanged} breadcrumb={breadcrumb} tab={tab} onTabChange={onTabChange} />
  ) : (
    <ModelsDesktop onChanged={onChanged} breadcrumb={breadcrumb} tab={tab} onTabChange={onTabChange} />
  )
}
