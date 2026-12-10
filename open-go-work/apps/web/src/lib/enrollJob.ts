/** 一键接入(SSH)纯函数:进度映射、错误呈现、回连地址提示、表单校验与请求体拼装。
 *  不 import React/fetch,tests/enrollJob.test.ts 直测。 */
import { isValidMachineName, type AssessmentItem, type EnrollLabel } from "./machines.ts"

export const DEFAULT_WORK_DIR = "~/workspace"
const DEFAULT_SSH_PORT = 22
const MAX_PORT = 65_535

export type JobState = "connecting" | "running" | "waiting_online" | "assessing" | "done" | "failed" | "cancelled"

export interface JobError {
  code: string
  message: string
}

export interface EnrollJobView {
  state: JobState
  step: string | null
  log: { seq: number; text: string }[]
  error: JobError | null
  assessment: { verdict: string; items: AssessmentItem[] } | null
  node_id: number | null
}

export const TERMINAL_STATES: readonly JobState[] = ["done", "failed", "cancelled"]

export function isTerminal(state: JobState): boolean {
  return TERMINAL_STATES.includes(state)
}

// ------------------------------------------------------------------ 进度

export interface ProgressRow {
  key: string
  label: string
  /** 后端 step 字段里属于这一行的值(supervise 与 waiting_online 合并成一行) */
  steps: readonly string[]
}

export const ENROLL_PROGRESS: readonly ProgressRow[] = [
  { key: "connect", label: "连接 SSH", steps: ["connecting"] },
  { key: "preflight", label: "远端自检", steps: ["preflight"] },
  { key: "node", label: "检测 Node", steps: ["node"] },
  { key: "bundle", label: "安装节点", steps: ["bundle"] },
  { key: "doctor", label: "环境检查", steps: ["doctor"] },
  { key: "enroll", label: "注册", steps: ["enroll"] },
  { key: "online", label: "启动并等待上线", steps: ["supervise", "waiting_online"] },
  { key: "assess", label: "复检", steps: ["assessing"] },
]

export type ProgressStatus = "pending" | "active" | "done" | "failed"

/** 每一行的状态:成功时全部 done;失败时出错的那一行标 failed;取消时当前行回到 pending。 */
export function progressStatuses(view: Pick<EnrollJobView, "state" | "step">): ProgressStatus[] {
  if (view.state === "done") return ENROLL_PROGRESS.map(() => "done")
  // 还没收到任何 OGW-STEP 时,正在做的是第一步(连接)
  const current = view.step === null ? 0 : ENROLL_PROGRESS.findIndex((row) => row.steps.includes(view.step ?? ""))
  if (current < 0) return ENROLL_PROGRESS.map(() => "pending")
  const atCurrent: ProgressStatus = view.state === "failed" ? "failed" : view.state === "cancelled" ? "pending" : "active"
  return ENROLL_PROGRESS.map((_, index) => (index < current ? "done" : index === current ? atCurrent : "pending"))
}

// ------------------------------------------------------------------ 错误

export type ErrorAction = "retry" | "trust_host_key" | "view_machine" | "none"

export interface DescribedError {
  title: string
  hint: string
  action: ErrorAction
  /** 能否用「吊销并重装」解决:机器上已有节点身份、或节点装好了却没回连 */
  reinstallable: boolean
}

const JOB_ERRORS: Record<string, DescribedError> = {
  bundle_missing: { title: "节点运行包未构建", hint: "控制面机器上还没有构建节点运行包;请先用「手动接入」,或让管理员重新发版后再试", action: "none", reinstallable: false },
  name_taken: { title: "机器名称已被占用", hint: "换一个名称", action: "none", reinstallable: false },
  too_many_jobs: { title: "同时接入的机器太多", hint: "等其他接入任务结束后再试", action: "none", reinstallable: false },
  ssh_unreachable: { title: "连不上这台机器", hint: "检查地址、端口和防火墙", action: "retry", reinstallable: false },
  ssh_auth_failed: { title: "SSH 认证失败", hint: "检查用户名、密码或私钥(私钥口令是否正确)", action: "retry", reinstallable: false },
  host_key_changed: { title: "主机指纹变了", hint: "如果这台机器重装过系统,可以信任新指纹并重试;否则请先确认没有中间人", action: "trust_host_key", reinstallable: false },
  unsupported_platform: { title: "不支持这台机器", hint: "一键接入目前只支持 Linux(x64 或 arm64,glibc 2.28 以上);其他系统请用手动接入", action: "none", reinstallable: false },
  node_unavailable: { title: "远端装不上 Node 24", hint: "检查远端到 nodejs.org(或镜像)的网络,或先手动安装 Node 24", action: "retry", reinstallable: false },
  env_blocked: { title: "环境检查未通过", hint: "按下面的修复命令处理后,点「重新检查并接入」", action: "retry", reinstallable: false },
  already_enrolled: { title: "这台机器已经接入过", hint: "到机器列表里查看它;如果它连的是别的控制面、或想重新来过,可以「吊销并重装」", action: "view_machine", reinstallable: true },
  enroll_failed: { title: "注册失败", hint: "令牌过期时重新接入即可", action: "retry", reinstallable: false },
  install_failed: { title: "安装失败", hint: "原因见下面的日志", action: "retry", reinstallable: true },
  online_timeout: { title: "节点已安装,但没有回连控制面", hint: "检查远端能否访问回连地址;改好后重新接入即可", action: "retry", reinstallable: true },
}

export function describeJobError(error: JobError): DescribedError {
  return JOB_ERRORS[error.code] ?? { title: "接入失败", hint: error.message, action: "retry", reinstallable: false }
}

/** already_enrolled 的文案形如 "already enrolled name=x node_id=3":取出 node_id 以便跳到该机器。 */
export function nodeIdFromMessage(message: string): number | null {
  const match = /node_id=(\d+)/.exec(message)
  return match ? Number(match[1]) : null
}

// ------------------------------------------------------------------ 回连地址

/** 远端机器访问不到控制面的回环地址:127.x、localhost、::1、0.0.0.0。 */
export function isLoopbackServerUrl(url: string): boolean {
  let host: string
  try {
    host = new URL(url).hostname.toLowerCase()
  } catch {
    return false
  }
  return host === "localhost" || host.endsWith(".localhost") || host === "[::1]" || host === "0.0.0.0" || /^127\./.test(host)
}

// ------------------------------------------------------------------ 表单

export interface EnrollForm {
  name: string
  label: EnrollLabel
  host: string
  port: string
  user: string
  authMethod: "password" | "key"
  password: string
  privateKey: string
  keyPath: string
  passphrase: string
  workDir: string
  serverUrl: string
}

function parsePort(raw: string): number | null {
  const text = raw.trim()
  if (text === "") return DEFAULT_SSH_PORT
  if (!/^\d+$/.test(text)) return null
  const port = Number(text)
  return port >= 1 && port <= MAX_PORT ? port : null
}

/** 会出错的表单字段;私钥内容与私钥路径二选一,错误统一挂在私钥内容上。 */
export type EnrollField = "name" | "host" | "port" | "user" | "password" | "privateKey" | "serverUrl"
export type EnrollFieldErrors = Partial<Record<EnrollField, string>>

/** 字段在界面上的先后:validateEnrollForm 报的「第一条」就按这个顺序取,两者不会说法不一。 */
export const ENROLL_FIELD_ORDER: readonly EnrollField[] = ["name", "host", "port", "user", "password", "privateKey", "serverUrl"]

/** 一次给出所有字段的错误,供表单内联展示;通过的字段不出现在结果里。 */
export function enrollFieldErrors(form: EnrollForm): EnrollFieldErrors {
  const errors: EnrollFieldErrors = {}
  if (!isValidMachineName(form.name.trim())) errors.name = "名称只能用字母、数字、点、下划线、短横线(1-64 位)"
  if (form.host.trim() === "") errors.host = "请填写主机地址"
  if (parsePort(form.port) === null) errors.port = `端口必须是 1-${MAX_PORT} 的整数`
  if (form.user.trim() === "") errors.user = "请填写用户名"
  if (form.authMethod === "password" && form.password === "") errors.password = "请填写密码"
  if (form.authMethod === "key" && form.privateKey.trim() === "" && form.keyPath.trim() === "") {
    errors.privateKey = "请粘贴私钥内容,或填写控制面机器上的私钥文件路径"
  }
  if (!/^https?:\/\/\S+$/.test(form.serverUrl.trim())) errors.serverUrl = "回连地址必须是 http:// 或 https:// 开头的地址"
  return errors
}

/** 返回第一条错误文案;通过则为 null。 */
export function validateEnrollForm(form: EnrollForm): string | null {
  const errors = enrollFieldErrors(form)
  const first = ENROLL_FIELD_ORDER.find((field) => errors[field] !== undefined)
  return first === undefined ? null : (errors[first] ?? null)
}

/** 端口留空按 22 处理;非法返回 null。展示层拼 SSH 地址时复用,保证与请求体一致。 */
export function effectivePort(raw: string): number | null {
  return parsePort(raw)
}

export type EnrollJobAuth =
  | { method: "password"; password: string }
  | { method: "key"; private_key?: string; key_path?: string; passphrase?: string }

export interface EnrollJobBody {
  name: string
  label: EnrollLabel
  ssh: { host: string; port: number; user: string; auth: EnrollJobAuth }
  work_dir: string
  server_url: string
  replace_host_key: boolean
  /** 吊销同名旧节点并清掉远端旧身份后重装(破坏性,界面二次确认) */
  reinstall: boolean
}

function buildAuth(form: EnrollForm): EnrollJobAuth {
  // 密码原样发送:首尾空格也可能是密码的一部分
  if (form.authMethod === "password") return { method: "password", password: form.password }
  const privateKey = form.privateKey.trim()
  const keyPath = form.keyPath.trim()
  return {
    method: "key",
    ...(privateKey ? { private_key: form.privateKey } : {}),
    ...(keyPath ? { key_path: keyPath } : {}),
    ...(form.passphrase ? { passphrase: form.passphrase } : {}),
  }
}

/** 「吊销并重装」前给用户看的确认文案:说清楚会发生什么。 */
export const REINSTALL_CONFIRM =
  "吊销并重装会:吊销控制台里这台机器的旧节点、清除机器上的旧身份并重新注册;" +
  "原来绑定在它上面的项目会自动迁到新节点,正在进行的远端会话会中断。继续吗?"

/** 同一份后果拆成条目,给应用内确认面板逐条列出(与 REINSTALL_CONFIRM 说的是同一件事)。 */
export const REINSTALL_EFFECTS: readonly string[] = [
  "吊销控制台里这台机器的旧节点",
  "清除机器上的旧身份并重新注册",
  "原来绑定在它上面的项目自动迁到新节点",
  "正在进行的远端会话会中断",
]

/** 前置条件:validateEnrollForm 已通过。 */
export function buildEnrollJobBody(form: EnrollForm, replaceHostKey: boolean, reinstall = false): EnrollJobBody {
  return {
    name: form.name.trim(),
    label: form.label,
    ssh: {
      host: form.host.trim(),
      port: parsePort(form.port) ?? DEFAULT_SSH_PORT,
      user: form.user.trim(),
      auth: buildAuth(form),
    },
    work_dir: form.workDir.trim() || DEFAULT_WORK_DIR,
    server_url: form.serverUrl.trim().replace(/\/+$/, ""),
    replace_host_key: replaceHostKey,
    reinstall,
  }
}
