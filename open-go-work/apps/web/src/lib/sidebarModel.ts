/** 侧栏数据模型(纯函数,tests/sidebarModel.test.ts 直测):
 *  机器 -> 项目 -> 会话三层树 + 会话状态(运行中 / 待审批 / 空闲)+ 搜索与机器筛选 + 汇总。
 *  组件只负责渲染,不在组件里养分组、过滤与计数逻辑。 */
import { formatRelative, KIND_LABEL, type Machine, type MachineRef } from "./machines.ts"

/** /api/session-activity 的回包:以 cc_session_id 为键。 */
export interface Activity {
  running: string[]
  waiting: string[]
}

export type SessionState = "running" | "waiting" | "idle"

export const SERVER_ID = "server"
const RUNNING_HINT = "运行中"
const WAITING_HINT = "待审批"

export interface ProjectLite {
  id: number
  name: string
  machine?: MachineRef | null
}

export interface SessionLite {
  id: number
  title: string
  cc_session_id?: string | null
  updated_at: string
}

export interface TreeSession {
  id: number
  title: string
  cc: string | null
  state: SessionState
  /** 行右侧提示:运行中 / 待审批 / 相对时间 */
  hint: string
}

export interface TreeProject {
  id: number
  name: string
  sessions: TreeSession[]
  running: number
  waiting: number
}

export interface TreeMachine {
  id: string
  name: string
  kind: MachineRef["kind"]
  online: boolean
  /** 内存已用百分比;服务器、离线或未上报为 null */
  memoryPercent: number | null
  projects: TreeProject[]
  running: number
  waiting: number
}

/** 待审批优先于运行中(它在等你);池里不在途的一律空闲。 */
export function sessionState(cc: string | null | undefined, activity: Activity): SessionState {
  if (!cc) return "idle"
  if (activity.waiting.includes(cc)) return "waiting"
  if (activity.running.includes(cc)) return "running"
  return "idle"
}

const KIND_RANK: Record<MachineRef["kind"], number> = { server: 0, local: 1, remote: 2 }

export interface BuildTreeInput {
  projects: ProjectLite[]
  sessions: Record<number, SessionLite[] | undefined>
  activity: Activity
  machines: Machine[]
  query: string
  /** "all" 或机器 id */
  machineFilter: string
  now: Date
}

function hintOf(state: SessionState, updatedAt: string, now: Date): string {
  if (state === "running") return RUNNING_HINT
  if (state === "waiting") return WAITING_HINT
  return formatRelative(updatedAt, now)
}

export function buildTree(input: BuildTreeInput): TreeMachine[] {
  const q = input.query.trim().toLowerCase()
  const memoryById = new Map(input.machines.map((m) => [m.id, m.memory?.used_percent ?? null]))
  const groups = new Map<string, TreeMachine>()

  for (const p of input.projects) {
    const ref = p.machine ?? null
    const id = ref?.id ?? SERVER_ID
    if (input.machineFilter !== "all" && input.machineFilter !== id) continue
    const kind = ref?.kind ?? "server"
    const machineName = kind === "server" ? KIND_LABEL.server : (ref?.name ?? id)

    const all = input.sessions[p.id] ?? []
    // 命中项目名或机器名:保留其全部会话;否则只留标题命中的
    const wholeMatch = !q || p.name.toLowerCase().includes(q) || machineName.toLowerCase().includes(q)
    const kept = wholeMatch ? all : all.filter((s) => s.title.toLowerCase().includes(q))
    if (q && !wholeMatch && kept.length === 0) continue

    const sessions: TreeSession[] = kept.map((s) => {
      const cc = s.cc_session_id ?? null
      const state = sessionState(cc, input.activity)
      return { id: s.id, title: s.title, cc, state, hint: hintOf(state, s.updated_at, input.now) }
    })
    const project: TreeProject = {
      id: p.id,
      name: p.name,
      sessions,
      running: sessions.filter((s) => s.state === "running").length,
      waiting: sessions.filter((s) => s.state === "waiting").length,
    }

    let group = groups.get(id)
    if (!group) {
      group = {
        id,
        name: machineName,
        kind,
        online: ref ? ref.online : true,
        memoryPercent: memoryById.get(id) ?? null,
        projects: [],
        running: 0,
        waiting: 0,
      }
      groups.set(id, group)
    }
    group.projects.push(project)
    group.running += project.running
    group.waiting += project.waiting
  }

  return [...groups.values()].sort(
    (a, b) => KIND_RANK[a.kind] - KIND_RANK[b.kind] || a.name.localeCompare(b.name),
  )
}

export function activityTotals(tree: TreeMachine[]): { running: number; waiting: number; active: number } {
  const running = tree.reduce((n, m) => n + m.running, 0)
  const waiting = tree.reduce((n, m) => n + m.waiting, 0)
  return { running, waiting, active: running + waiting }
}

export interface WaitingRef {
  sessionId: number
  title: string
  cc: string | null
  projectId: number
  projectName: string
}

/** 顶部「待你处理」提醒指向的第一条待审批会话。 */
export function firstWaiting(tree: TreeMachine[]): WaitingRef | null {
  for (const m of tree) {
    for (const p of m.projects) {
      const s = p.sessions.find((x) => x.state === "waiting")
      if (s) return { sessionId: s.id, title: s.title, cc: s.cc, projectId: p.id, projectName: p.name }
    }
  }
  return null
}

export interface StatusSummary {
  issues: number
  label: string
  tone: "ok" | "warn" | "bad" | "muted"
}

/** 底部状态胶囊:机器人在线 + 各通道灯收成一句话,取代常驻的三行红字;细节点开才看。
 *  机器人离线是最严重的(红);通道灯有异常是黄色提醒;botRunning 为 null = 还在连接。 */
export function statusSummary(input: { botRunning: boolean | null; lamps: { ok: boolean }[] }): StatusSummary {
  if (input.botRunning === null) return { issues: 0, label: "连接中", tone: "muted" }
  if (!input.botRunning) return { issues: 1, label: "机器人离线", tone: "bad" }
  const issues = input.lamps.filter((l) => !l.ok).length
  return issues > 0
    ? { issues, label: `${issues} 项需关注`, tone: "warn" }
    : { issues: 0, label: "运行正常", tone: "ok" }
}

/** 全局进行中数量(图标轨角标用):待审批的会话在池里同样是忙线,只算一次,归入 waiting。 */
export function activityCounts(activity: Activity): { running: number; waiting: number; active: number } {
  const waiting = activity.waiting.length
  const running = activity.running.filter((cc) => !activity.waiting.includes(cc)).length
  return { running, waiting, active: running + waiting }
}
