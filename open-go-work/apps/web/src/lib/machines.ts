/** 机器(open-workd 纳管)纯函数:分组排序、状态徽标、评估项分级、启动命令拼装、
 *  项目归属可用性。不 import React/fetch,tests/machines.test.ts 直测。 */

export const SERVER_MACHINE_ID = "server"

export type MachineKind = "server" | "local" | "remote"
export type Availability = "available" | "readonly" | "unassigned"
export type ModelSource = "gateway" | "subscription"
export type EnrollLabel = "local" | "remote"

/** 一键接入用过的连接信息(后端 SshTargetView):不含密码与私钥内容。 */
export interface SshTarget {
  host: string
  port: number
  user: string
  auth: "password" | "key"
  key_path: string | null
}

export type MemoryLevel = "ok" | "warn" | "critical"

/** 节点最近一次心跳的内存快照;占比与分级由服务端算好,前端只展示。 */
export interface MachineMemory {
  total_bytes: number
  available_bytes: number
  process_rss_bytes: number
  used_percent: number
  level: MemoryLevel
}

export interface Machine {
  id: string
  kind: MachineKind
  name: string
  online: boolean
  state: string | null
  latest_verdict: string | null
  model_source: ModelSource | null
  open_workd_version: string | null
  os: string | null
  arch: string | null
  last_heartbeat_at: string | null
  project_count: number
  availability: Availability
  reason: string
  /** 节点上报的工作目录白名单(服务器行为空数组):新建远端项目时自动拼路径 */
  work_dirs?: string[]
  /** 节点 Claude Code 版本(体检解析;未体检/未装为 null) */
  claude_version?: string | null
  /** 经一键接入创建的节点才有;手动接入为 null(旧接口缺省为 undefined) */
  ssh_target?: SshTarget | null
  /** 内存快照:离线或旧节点未上报为 null;旧接口缺省为 undefined */
  memory?: MachineMemory | null
  /** 用户标签(可改)与系统标签(只读,服务端现算);旧接口缺省为 undefined */
  tags?: string[]
  system_tags?: string[]
}

export interface AssessmentItem {
  id: string
  ok: boolean
  level: "hard" | "soft"
  detail: string
  fix?: string | null
}

export interface MachineDetail extends Machine {
  assessment: { checked_at: string | null; verdict: string; items: AssessmentItem[] } | null
  projects: { id: number; name: string }[]
}

/** 项目上携带的归属机器快照(后端 MachineRef)。 */
export interface MachineRef {
  id: string
  kind: MachineKind
  name: string
  online: boolean
  availability: Availability
  reason: string
  /** 节点的模型来源;服务器/旧后端为 null 或缺省 */
  model_source?: ModelSource | null
}

/** 订阅机器用 CC 自带别名(与后端 SUBSCRIPTION_MODELS 同序同值;别名由 CC 解析到账号可用的最新版)。 */
export const SUBSCRIPTION_MODELS = ["opus", "sonnet", "haiku"] as const

export interface ModelOptions {
  aliases: readonly string[]
  /** 「默认」一行的说明文案 */
  defaultHint: string
}

/** 会话模型菜单的选项空间:订阅机器是 CC 别名,其余是平台网关目录里启用的别名。 */
export function modelOptions(machine: MachineRef | null | undefined, gatewayAliases: readonly string[]): ModelOptions {
  if (machine?.model_source === "subscription") {
    return { aliases: SUBSCRIPTION_MODELS, defaultHint: "跟随机器订阅账号" }
  }
  return { aliases: gatewayAliases, defaultHint: "跟随项目" }
}

/** 徽标语气:映射到 tailwind token,由 shared.tsx 落成 class。 */
export type Tone = "ok" | "warn" | "bad" | "muted"

export interface Badge {
  label: string
  tone: Tone
}

export const KIND_LABEL: Record<MachineKind, string> = {
  server: "服务器",
  local: "本机",
  remote: "远端",
}

export const MODEL_SOURCE_LABEL: Record<ModelSource, string> = {
  gateway: "平台模型网关",
  subscription: "机器上的订阅",
}

export const MODEL_SOURCE_HINT: Record<ModelSource, string> = {
  gateway: "模型请求经控制面网关转发,真实密钥只在控制面,机器上不落盘。",
  subscription: "使用目标机器上已登录的订阅(如 Claude Code 登录态),不经控制面网关,用量不计入平台。",
}

/** 吊销态不单独成 state:后端以 availability=unassigned 表达。 */
const NODE_STATE_BADGE: Record<string, Badge> = {
  running: { label: "运行中", tone: "ok" },
  pending: { label: "待接入", tone: "warn" },
  waiting: { label: "待评估通过", tone: "warn" },
  degraded: { label: "降级", tone: "warn" },
  failed: { label: "故障", tone: "bad" },
  stopping: { label: "停止中", tone: "muted" },
  disabled: { label: "已停用", tone: "muted" },
  stale: { label: "失联", tone: "bad" },
}

const VERDICT_BADGE: Record<string, Badge> = {
  ready: { label: "通过", tone: "ok" },
  conditional: { label: "有告警", tone: "warn" },
  blocked: { label: "未通过", tone: "bad" },
}

export function stateBadge(machine: Pick<Machine, "kind" | "state" | "online" | "availability">): Badge {
  if (machine.kind === "server") return { label: "在线", tone: "ok" }
  if (machine.availability === "unassigned") return { label: "已吊销", tone: "muted" }
  const known = machine.state ? NODE_STATE_BADGE[machine.state] : undefined
  if (known) return known
  return machine.online ? { label: "在线", tone: "ok" } : { label: "离线", tone: "bad" }
}

export function verdictBadge(verdict: string | null): Badge {
  if (!verdict) return { label: "未评估", tone: "muted" }
  return VERDICT_BADGE[verdict] ?? { label: verdict, tone: "muted" }
}

/** 评估项分级:通过 PASS;未过且 soft = WARN(不阻断);未过且 hard = FAIL(阻断接管)。 */
export type AssessmentGrade = "PASS" | "WARN" | "FAIL"

export function gradeItem(item: Pick<AssessmentItem, "ok" | "level">): AssessmentGrade {
  if (item.ok) return "PASS"
  return item.level === "soft" ? "WARN" : "FAIL"
}

const GRADE_ORDER: Record<AssessmentGrade, number> = { FAIL: 0, WARN: 1, PASS: 2 }

/** 评估项排序:FAIL 在前、WARN 次之、PASS 最后;同级保持后端顺序(稳定排序)。 */
export function sortAssessmentItems(items: AssessmentItem[]): AssessmentItem[] {
  return [...items].sort((a, b) => GRADE_ORDER[gradeItem(a)] - GRADE_ORDER[gradeItem(b)])
}

export interface MachineGroups {
  server: Machine | null
  local: Machine[]
  remote: Machine[]
}

/** 分组:服务器置顶单列,其后本机、远端两组;组内按名称排序(稳定、可预期)。 */
export function groupMachines(machines: Machine[]): MachineGroups {
  const byName = (a: Machine, b: Machine) => a.name.localeCompare(b.name)
  return {
    server: machines.find((m) => m.kind === "server") ?? null,
    local: machines.filter((m) => m.kind === "local").sort(byName),
    remote: machines.filter((m) => m.kind === "remote").sort(byName),
  }
}

const SECOND = 1
const MINUTE = 60
const HOUR = 3600
const DAY = 86_400

/** 相对时间,秒级精度起步:12 秒前 / 3 分钟前 / 2 小时前 / 5 天前。空值 = 从未。 */
export function formatRelative(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "从未"
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return "从未"
  const sec = Math.max(0, Math.floor((now.getTime() - then) / 1000))
  if (sec < MINUTE) return `${sec * SECOND} 秒前`
  if (sec < HOUR) return `${Math.floor(sec / MINUTE)} 分钟前`
  if (sec < DAY) return `${Math.floor(sec / HOUR)} 小时前`
  return `${Math.floor(sec / DAY)} 天前`
}

/** 机器行副标题:系统/架构 · 节点程序版本 · Claude Code 版本 · SSH 地址(仅一键接入的机器)。
 *  CC 版本每台机器各自一份(服务器与各节点可以不同),机器页一眼能对出来。 */
export function machineSubline(m: Machine): string {
  const target = m.ssh_target
  const parts = [
    m.os && m.arch ? `${m.os}/${m.arch}` : m.os,
    m.open_workd_version ? `v${m.open_workd_version}` : null,
    m.claude_version ? `CC ${m.claude_version}` : null,
    target ? `${target.user}@${target.host}:${target.port}` : null,
  ]
  return parts.filter(Boolean).join(" · ")
}

const GIB = 1024 ** 3
const MIB = 1024 ** 2

export interface MemorySummary {
  text: string
  level: MemoryLevel | "unknown"
  /** 节点进程自身占用(open-workd,不含它拉起的 CC);未上报为空串 */
  rss: string
}

function formatMib(bytes: number): string {
  return `${Math.round(bytes / MIB)} MiB`
}

/** 机器内存展示:服务器与离线机器不展示(null);在线但没上报(旧节点)明示「未上报」。 */
export function memorySummary(m: Machine): MemorySummary | null {
  if (m.kind === "server" || !m.online) return null
  const mem = m.memory
  if (!mem) return { text: "未上报", level: "unknown", rss: "" }
  const used = Math.max(mem.total_bytes - mem.available_bytes, 0)
  return {
    text: `${(used / GIB).toFixed(1)} / ${(mem.total_bytes / GIB).toFixed(1)} GiB (${mem.used_percent}%)`,
    level: mem.level,
    rss: `进程 ${formatMib(mem.process_rss_bytes)}`,
  }
}

/** 列表行告警徽标:只在内存吃紧时出现,平时不占位。 */
export function memoryAlertBadge(m: Machine): Badge | null {
  if (m.kind === "server" || !m.online || !m.memory) return null
  if (m.memory.level === "ok") return null
  return {
    label: `内存 ${m.memory.used_percent}%`,
    tone: m.memory.level === "critical" ? "bad" : "warn",
  }
}

export interface EnrollCommandInput {
  serverOrigin: string
  token: string
  name: string
  label: EnrollLabel
}

/** 启动命令:令牌用 --token=<值> 形式(令牌以 owt_ 开头,避免被当作选项值歧义)。 */
export function buildEnrollCommand(input: EnrollCommandInput): string {
  return `open-workd enroll --server ${input.serverOrigin} --token=${input.token} --name ${input.name} --label ${input.label}`
}

export const INSTALL_HINT = "在目标机器上安装 open-workd(Node 24+),然后执行:"
export const ENROLL_TOKEN_NOTE = "令牌只显示一次,10 分钟内有效"

/** 机器名规则与后端 MachinePatch.name 一致。 */
const MACHINE_NAME_PATTERN = /^[A-Za-z0-9._-]{1,64}$/
export function isValidMachineName(name: string): boolean {
  return MACHINE_NAME_PATTERN.test(name)
}

// ------------------------------------------------------------------ 项目归属

export interface ProjectMachineView {
  machine: MachineRef | null | undefined
}

/** 项目在界面上的归属锁:locked = 对话/终端/写文件/git 禁用;remote = 远端不支持项提示。 */
export interface ProjectLock {
  locked: boolean
  remote: boolean
  reason: string
  /** available 但带降级说明时的黄色提示(不禁用) */
  notice: string
}

const NO_LOCK: ProjectLock = { locked: false, remote: false, reason: "", notice: "" }

/** machine 缺省(旧后端/open-workd 未装配)按服务器项目处理,保持原行为。 */
export function projectLock(machine: MachineRef | null | undefined): ProjectLock {
  if (!machine || machine.kind === "server") return NO_LOCK
  if (machine.availability === "available") {
    return { locked: false, remote: true, reason: "", notice: machine.reason }
  }
  const fallback = machine.availability === "unassigned" ? "项目未分配可用机器" : "机器不可用,项目只读"
  return { locked: true, remote: true, reason: machine.reason || fallback, notice: "" }
}

/** 发送钮兼停止钮:锁定时禁发送,但任务进行中(busy)必须仍可停止——机器掉线不能让人停不掉在跑的任务。 */
export function sendButtonDisabled(lock: Pick<ProjectLock, "locked">, busy: boolean): boolean {
  return lock.locked && !busy
}

export interface ProjectBadge {
  label: string
  online: boolean
  tone: Tone
}

/** 归属徽标:服务器 / 机器名 + 在线态;不可用档的语气升级。 */
export function projectBadge(machine: MachineRef | null | undefined): ProjectBadge {
  if (!machine || machine.kind === "server") {
    return { label: machine?.name || KIND_LABEL.server, online: true, tone: "muted" }
  }
  const tone: Tone =
    machine.availability === "unassigned" ? "muted" : machine.availability === "readonly" ? "bad" : machine.online ? "ok" : "bad"
  return { label: machine.name, online: machine.online, tone }
}

/** 远端项目不支持的功能清单(UI 统一用这一句提示)。 */
export const REMOTE_UNSUPPORTED_TEXT = "远端项目暂不支持"
export const REMOTE_UNSUPPORTED_FEATURES = ["原始转录", "回退", "用量", "workflow 进度"] as const

// ------------------------------------------------------------------ 错误解析

export interface ParsedApiError {
  code: string | null
  message: string
}

/** 解析 FastAPI 错误体:detail 可能是字符串,或 {code, message}(409 machine_unavailable 等)。 */
export function parseApiError(body: unknown, status: number): ParsedApiError {
  const fallback = `HTTP ${status}`
  if (typeof body !== "object" || body === null) return { code: null, message: fallback }
  const detail = (body as { detail?: unknown }).detail
  if (typeof detail === "string") return { code: null, message: detail }
  if (typeof detail === "object" && detail !== null) {
    const d = detail as { code?: unknown; message?: unknown }
    const code = typeof d.code === "string" ? d.code : null
    const message = typeof d.message === "string" ? d.message : code ?? fallback
    return { code, message }
  }
  return { code: null, message: fallback }
}

/** 带错误码的异常:调用方可按 code 区分 machine_unavailable / remote_unsupported。 */
export class ApiRequestError extends Error {
  readonly code: string | null
  readonly status: number
  constructor(parsed: ParsedApiError, status: number) {
    super(parsed.message)
    this.name = "ApiRequestError"
    this.code = parsed.code
    this.status = status
  }
}
