/** 变体分流:窄屏 Mobile 皮,宽屏 Desktop 皮(useIsMobile 同 pages 范式)。 */
import { useIsMobile } from "@/hooks/useIsMobile"

import { McpCard as McpCardDesktop } from "./McpCard.desktop"
import { McpCard as McpCardMobile } from "./McpCard.mobile"

export function McpCard() {
  const isMobile = useIsMobile()
  return isMobile ? <McpCardMobile /> : <McpCardDesktop />
}
