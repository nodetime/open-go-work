/** 审批卡入口(desktop/mobile 双版本):ChatPage 的 desktop/mobile 两版
 *  共用本路径引入(路径与导出名不变),分流因此落在本层——useIsMobile
 *  选皮;useApprovalQueue 也挂在本层,视口切换只换渲染树,轮询/裁决态
 *  不重挂不丢(与 chat 页 index 同一设计)。逻辑见 approvalShared。 */
import { useIsMobile } from "@/hooks/useIsMobile"
import { useApprovalQueue } from "@/components/approvalShared"
import { ApprovalCard as DesktopApprovalCard } from "@/components/desktop/ApprovalCard"
import { ApprovalCard as MobileApprovalCard } from "@/components/mobile/ApprovalCard"

export function ApprovalCard({ sessionId }: { sessionId?: string | null }) {
  const isMobile = useIsMobile()
  const queue = useApprovalQueue(sessionId)
  return isMobile ? <MobileApprovalCard queue={queue} /> : <DesktopApprovalCard queue={queue} />
}
