/** 文件栏/仓库面板分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 @/pages/FilePanel、@/pages/GitPane 维持原导出不变。 */
import { useIsMobile } from "@/hooks/useIsMobile"
import { FilePanelDesktop, GitPaneDesktop } from "./Desktop"
import { FilePanelMobile, GitPaneMobile } from "./Mobile"
import type { FilePanelProps, GitPaneProps } from "./shared"

export type { FileSource, FilePanelProps, GitPaneProps } from "./shared"

export function FilePanel(props: FilePanelProps) {
  const isMobile = useIsMobile()
  return isMobile ? <FilePanelMobile {...props} /> : <FilePanelDesktop {...props} />
}

export function GitPane(props: GitPaneProps) {
  const isMobile = useIsMobile()
  return isMobile ? <GitPaneMobile {...props} /> : <GitPaneDesktop {...props} />
}
