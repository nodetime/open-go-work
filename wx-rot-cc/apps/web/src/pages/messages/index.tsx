import { useIsMobile } from "@/hooks/useIsMobile"
import { MessagesDesktop } from "./Desktop"
import { MessagesMobile } from "./Mobile"
import type { MessagesPageProps } from "./shared"

/** 消息页分流(desktop/mobile 双版本):<768px 走 Mobile,否则 Desktop。
 *  逻辑共享在 ./shared,两版只分皮;对 App.tsx 维持 MessagesPage 导出不变。 */
export function MessagesPage(props: MessagesPageProps) {
  const isMobile = useIsMobile()
  return isMobile ? <MessagesMobile {...props} /> : <MessagesDesktop {...props} />
}
