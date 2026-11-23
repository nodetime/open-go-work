/** 项目工作台页(IA 2026-11-23:砍「对话」tab 后的唯一入口)。
 *  原对话页(chat)与项目页(projects)合并:会话是项目的子资源,
 *  「＋新聊天」是动作不是页面。壳层组合 useChat(整棵会话逻辑树)+
 *  项目详情插槽,按视口选皮(desktop/mobile);逻辑各自留在
 *  hooks/useChat 与 pages/projects/shared,此处只做装配。 */
import { useCallback, useState } from "react"
import { useNavigate } from "react-router-dom"
import { useIsMobile } from "@/hooks/useIsMobile"
import { useChat } from "@/hooks/useChat"
import type { Project } from "@/lib/projectsApi"
import { Desktop as ChatDesktop } from "@/pages/chat/Desktop"
import { Mobile as ChatMobile } from "@/pages/chat/Mobile"
import {
  GitImportForm,
  NewProjectForm,
  ProjectDetail,
} from "@/pages/projects/Desktop"
import { useProjectsPage } from "@/pages/projects/shared"
import type { RecentChat, WorkbenchSlot } from "@/pages/chat/workbench"

const RECENT_KEY = "wxrot.recentChats"
const RECENT_MAX = 5

function readRecent(): RecentChat[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]")
    return Array.isArray(v) ? v.slice(0, RECENT_MAX) : []
  } catch {
    return []
  }
}

export function ProjectsPage({
  projects,
  onChanged,
  routeProjectId,
  routeSessionCc,
  routeDetailPid,
  syncRoute,
}: {
  projects: Project[]
  onChanged: () => void
  routeProjectId: number | null
  routeSessionCc: string | null
  routeDetailPid: number | null
  syncRoute: (pid: number | null, cc: string | null) => void
}) {
  const navigate = useNavigate()
  const chat = useChat({ projects, routeProjectId, routeSessionCc, syncRoute })
  // 详情态 URL 化(/projects/:pid/d):全局左栏 ⚙ 与壳内同源联动
  const detailPid = routeDetailPid
  const [recent, setRecent] = useState<RecentChat[]>(readRecent)
  // 原 projects 页的新建表单逻辑(senders 从项目列表去重)原样复用
  const { senders, creating, toggleCreating, closeCreating } = useProjectsPage(
    projects,
    detailPid,
  )
  const isMobile = useIsMobile()

  const pushRecent = useCallback((r: RecentChat) => {
    setRecent((prev) => {
      const next = [r, ...prev.filter((x) => x.sid !== r.sid)].slice(0, RECENT_MAX)
      localStorage.setItem(RECENT_KEY, JSON.stringify(next))
      return next
    })
  }, [])

  /** 最近会话直达:切项目 + 选线(pickSession 需要对象,经 sessionsMap 找)。 */
  const openRecent = useCallback(
    (r: RecentChat) => {
      if (chat.projectId !== r.pid) chat.setProjectId(r.pid)
      const s = (chat.sessionsMap[r.pid] ?? []).find((x) => x.id === r.sid)
      if (s) chat.pickSession(s)
    },
    [chat],
  )

  const detailProject = projects.find((p) => p.id === detailPid) ?? null

  const workbench: WorkbenchSlot = {
    detailPid,
    openDetail: (pid) => navigate(`/projects/${pid}/d`),
    closeDetail: () => navigate(`/projects${detailPid != null ? `/${detailPid}` : ""}`),
    detailNode: detailProject ? (
      <ProjectDetail project={detailProject} onChanged={onChanged} />
    ) : null,
    creating,
    toggleCreating,
    newProjectNode: creating ? (
      <div className="space-y-2">
        <NewProjectForm
          senders={senders}
          onDone={() => {
            closeCreating()
            onChanged()
          }}
        />
        <GitImportForm
          onDone={() => {
            closeCreating()
            onChanged()
          }}
        />
      </div>
    ) : null,
    recent,
    openRecent,
  }

  // 会话点击包装:pick + 记最近(不动 useChat,壳层收口)
  const chatWithRecent: typeof chat = {
    ...chat,
    pickSession: (s: Parameters<typeof chat.pickSession>[0]) => {
      chat.pickSession(s)
      if (chat.projectId != null) {
        pushRecent({
          pid: chat.projectId,
          sid: s.id,
          title: s.title,
          cc: s.cc_session_id ?? null,
        })
      }
    },
  }

  if (projects.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-border px-6 py-16 text-center text-sm text-muted-foreground">
        还没有项目;先在微信给机器人发一条消息,或点左侧「新项目」新建。
      </div>
    )
  }
  return isMobile ? (
    <ChatMobile chat={chatWithRecent} workbench={workbench} />
  ) : (
    <ChatDesktop chat={chatWithRecent} workbench={workbench} />
  )
}
