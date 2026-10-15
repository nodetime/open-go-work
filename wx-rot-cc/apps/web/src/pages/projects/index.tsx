import { useIsMobile } from "@/hooks/useIsMobile"
import { ProjectsDesktop } from "./Desktop"
import { ProjectsMobile } from "./Mobile"
import type { ProjectsPageProps } from "./shared"

/** 项目页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 ProjectsPage 导出不变。 */
export function ProjectsPage(props: ProjectsPageProps) {
  const isMobile = useIsMobile()
  return isMobile ? <ProjectsMobile {...props} /> : <ProjectsDesktop {...props} />
}
