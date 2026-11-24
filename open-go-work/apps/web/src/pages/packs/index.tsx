import { useIsMobile } from "@/hooks/useIsMobile"
import type { Project } from "@/lib/projectsApi"
import { PacksDesktop } from "./Desktop"
import { PacksMobile } from "./Mobile"

/** 插件页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 PacksPage 导出不变。 */
export function PacksPage({
  projects,
  onChanged,
}: {
  projects: Project[]
  onChanged: () => void
}) {
  const isMobile = useIsMobile()
  return isMobile ? (
    <PacksMobile projects={projects} onChanged={onChanged} />
  ) : (
    <PacksDesktop projects={projects} onChanged={onChanged} />
  )
}
