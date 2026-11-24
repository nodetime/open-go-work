import { useIsMobile } from "@/hooks/useIsMobile"
import { SchedulesDesktop } from "./Desktop"
import { SchedulesMobile } from "./Mobile"

/** 定时任务页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 SchedulesPage 导出不变。 */
export function SchedulesPage() {
  const isMobile = useIsMobile()
  return isMobile ? <SchedulesMobile /> : <SchedulesDesktop />
}
