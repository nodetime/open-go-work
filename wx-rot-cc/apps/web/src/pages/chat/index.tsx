/** 对话页入口:同一份逻辑(useChat),按视口选皮(desktop/mobile)。
 *  视口切换时逻辑层不重挂——状态不丢,只换渲染树。 */
import type { Project } from "@/lib/projectsApi"
import { useIsMobile } from "@/hooks/useIsMobile"
import { useChat } from "@/hooks/useChat"
import { Desktop } from "./Desktop"
import { Mobile } from "./Mobile"

/** 对话:网页指挥数字员工——项目 > 会话两级,与微信各走各线。
 *  路由参数(/chat/:pid/s/:sid)由 App 解析透传,选中变化经 syncRoute 回写 URL。 */
export function ChatPage({
  projects,
  routeProjectId,
  routeSessionId,
  syncRoute,
}: {
  projects: Project[]
  routeProjectId: number | null
  routeSessionId: number | null
  syncRoute: (pid: number | null, sid: number | null) => void
}) {
  const chat = useChat({ projects, routeProjectId, routeSessionId, syncRoute })
  const isMobile = useIsMobile()
  if (projects.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
        还没有项目;先在微信给机器人发一条消息,或到「项目」页新建。
      </div>
    )
  }
  return isMobile ? <Mobile chat={chat} /> : <Desktop chat={chat} />
}
