/** 工作台插槽(IA 2026-11-23:砍「对话」tab,项目为中心)。
 *  chat 的 Desktop/Mobile 渲染树不变,经此插槽获得项目工作台能力:
 *  - detail:项目详情面板(原 projects 页的 ProjectDetail)在聊天主区切换
 *  - newProject:新建项目表单(aside/抽屉内展开)
 *  - recent:跨项目最近会话(壳层 localStorage 维护,点击直达)
 *  类型独占一文件:chat 与 projects 两侧共用,避免循环 import。 */
import type { ReactNode } from "react"

/** 最近会话条目(localStorage wxrot.recentChats,壳层读写)。 */
export interface RecentChat {
  pid: number
  sid: number
  title: string
  cc: string | null
}

export interface WorkbenchSlot {
  /** 非 null = 主区当前渲染项目详情(聊天区退场) */
  detailPid: number | null
  openDetail: (pid: number) => void
  closeDetail: () => void
  detailNode: ReactNode
  /** 新建项目表单(creating 展开时渲染 newProjectNode) */
  creating: boolean
  toggleCreating: () => void
  newProjectNode: ReactNode
  /** 最近会话(跨项目快进) */
  recent: RecentChat[]
  openRecent: (r: RecentChat) => void
}
