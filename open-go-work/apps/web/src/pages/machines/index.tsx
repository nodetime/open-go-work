import { useIsMobile } from "@/hooks/useIsMobile"
import { MachinesDesktop } from "./Desktop"
import { MachinesMobile } from "./Mobile"
import type { MachinesPageProps } from "./shared"

/** 机器页分流(desktop/mobile 双版本):<768px 走 Mobile;逻辑共享在 ./shared。 */
export function MachinesPage(props: MachinesPageProps) {
  const isMobile = useIsMobile()
  return isMobile ? <MachinesMobile {...props} /> : <MachinesDesktop {...props} />
}
