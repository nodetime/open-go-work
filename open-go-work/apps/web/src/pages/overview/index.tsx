import { useIsMobile } from "@/hooks/useIsMobile"
import { OverviewDesktop } from "./Desktop"
import { OverviewMobile } from "./Mobile"
import type { OverviewProps } from "./shared"

/** 概览页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 OverviewPage 导出不变。 */
export function OverviewPage(props: OverviewProps) {
  const isMobile = useIsMobile()
  return isMobile ? <OverviewMobile {...props} /> : <OverviewDesktop {...props} />
}
