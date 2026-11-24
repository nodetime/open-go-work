import { useIsMobile } from "@/hooks/useIsMobile"
import { SitesDesktop } from "./Desktop"
import { SitesMobile } from "./Mobile"

/** 站点/端口登记页分流(desktop/mobile 双版本):<768px 走 Mobile,
 *  否则 Desktop。逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持
 *  SitesPage 导出不变。 */
export function SitesPage() {
  const isMobile = useIsMobile()
  return isMobile ? <SitesMobile /> : <SitesDesktop />
}
