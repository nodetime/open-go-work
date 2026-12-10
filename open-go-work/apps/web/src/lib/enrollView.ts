/** 一键接入的展示层纯函数:耗时、步骤说明、进度播报、日志吸底、SSH 地址、私钥识别、结果标题与动作。
 *  业务规则仍在 enrollJob.ts;这里只决定「怎么说、先让用户点哪个」,不 import React,tests/enrollView.test.ts 直测。 */
import {
  ENROLL_PROGRESS,
  describeJobError,
  effectivePort,
  nodeIdFromMessage,
  type EnrollForm,
  type EnrollJobView,
  type ProgressStatus,
} from "./enrollJob.ts"
import { gradeItem } from "./machines.ts"

const MS_PER_SECOND = 1000
const SECONDS_PER_MINUTE = 60
const SECONDS_PER_HOUR = 3600
const DEFAULT_SSH_PORT = 22

// ------------------------------------------------------------------ 耗时

/** 已用时间:分:秒,超过一小时带小时位;用于进度头部的计时。 */
export function formatElapsed(ms: number): string {
  const total = Number.isFinite(ms) && ms > 0 ? Math.floor(ms / MS_PER_SECOND) : 0
  const hours = Math.floor(total / SECONDS_PER_HOUR)
  const minutes = Math.floor((total % SECONDS_PER_HOUR) / SECONDS_PER_MINUTE)
  const seconds = String(total % SECONDS_PER_MINUTE).padStart(2, "0")
  if (hours === 0) return `${minutes}:${seconds}`
  return `${hours}:${String(minutes).padStart(2, "0")}:${seconds}`
}

// ------------------------------------------------------------------ 步骤

/** 当前步骤下方的一句话说明:让用户知道这一步在干什么、慢的话为什么慢。键与 ENROLL_PROGRESS.key 一一对应。 */
export const STEP_HINTS: Readonly<Record<string, string>> = {
  connect: "用你填的凭据登录远端;第一次连接会记下主机指纹",
  preflight: "确认系统、架构与磁盘空间满足要求",
  node: "远端没有 Node 24 时会自动安装,网络慢时要一两分钟",
  bundle: "把节点运行包传到远端并解压",
  doctor: "检查节点运行所需的环境",
  enroll: "用一次性令牌向控制面注册这台机器",
  online: "启动节点进程,等它回连控制面",
  assess: "上线后再做一次完整评估",
}

export interface ProgressSummary {
  total: number
  done: number
  /** 正在进行或出错的那一行;没有则为 -1 */
  current: number
}

export function summarizeProgress(statuses: readonly ProgressStatus[]): ProgressSummary {
  return {
    total: statuses.length,
    done: statuses.filter((status) => status === "done").length,
    current: statuses.findIndex((status) => status === "active" || status === "failed"),
  }
}

/** 给读屏的进度播报:只在换步时变化,避免每秒轮询都打断用户。 */
export function progressAnnouncement(statuses: readonly ProgressStatus[]): string {
  const index = statuses.indexOf("active")
  if (index < 0) return ""
  return `第 ${index + 1} 步,共 ${statuses.length} 步:${ENROLL_PROGRESS[index]?.label ?? ""}`
}

// ------------------------------------------------------------------ 日志

/** 距底部多少像素以内算「在底部」:留一点余量,免得子像素误差让自动滚动失效。 */
export const LOG_STICK_THRESHOLD_PX = 24

export interface ScrollMetrics {
  scrollTop: number
  scrollHeight: number
  clientHeight: number
}

/** 用户停在底部时新日志自动跟随;上滑查看旧日志时不抢滚动。 */
export function isNearBottom(metrics: ScrollMetrics, threshold: number = LOG_STICK_THRESHOLD_PX): boolean {
  return metrics.scrollHeight - metrics.scrollTop - metrics.clientHeight <= threshold
}

// ------------------------------------------------------------------ SSH 地址

/** user@host:port,与机器列表副标题同一写法,用户在两处看到的是同一个东西。 */
export function sshAddress(form: Pick<EnrollForm, "user" | "host" | "port">): string {
  return `${form.user.trim()}@${form.host.trim()}:${effectivePort(form.port) ?? DEFAULT_SSH_PORT}`
}

// ------------------------------------------------------------------ 私钥

export type KeyHintTone = "ok" | "warn" | "bad"

export interface KeyHint {
  tone: KeyHintTone
  text: string
}

const PUBLIC_KEY_PATTERN = /^(ssh-(rsa|ed25519|dss)|ecdsa-sha2-|sk-(ssh|ecdsa)-)|-----BEGIN (RSA |SSH2 )?PUBLIC KEY-----/
const PRIVATE_BEGIN_PATTERN = /-----BEGIN ([A-Z0-9 ]*?) ?PRIVATE KEY-----/
const PRIVATE_END_PATTERN = /-----END [A-Z0-9 ]*PRIVATE KEY-----/
const KEY_KIND_LABEL: Readonly<Record<string, string>> = {
  OPENSSH: "OpenSSH",
  RSA: "RSA",
  EC: "EC",
  DSA: "DSA",
  ENCRYPTED: "PKCS#8",
  "": "PKCS#8",
}

/** 粘贴私钥后的即时识别:最常见的错是贴成公钥或 PuTTY 格式,提交前就指出来,省一次 SSH 认证失败。
 *  只做提示,不参与校验——认不出的格式仍可能被服务端接受。 */
export function privateKeyHint(text: string): KeyHint | null {
  const key = text.trim()
  if (key === "") return null
  if (PUBLIC_KEY_PATTERN.test(key)) {
    return { tone: "bad", text: "这是公钥。这里要的是私钥,通常是同名但不带 .pub 的那个文件" }
  }
  if (key.startsWith("PuTTY-User-Key-File")) {
    return { tone: "bad", text: "这是 PuTTY 格式(.ppk),请先用 PuTTYgen 导出为 OpenSSH 格式" }
  }
  const begin = PRIVATE_BEGIN_PATTERN.exec(key)
  if (!begin) return { tone: "warn", text: "没认出私钥格式:通常以 -----BEGIN ... PRIVATE KEY----- 开头" }
  if (!PRIVATE_END_PATTERN.test(key)) {
    return { tone: "warn", text: "私钥不完整:缺少结尾的 -----END ... PRIVATE KEY----- 行" }
  }
  const kindKey = begin[1] ?? ""
  const kind = KEY_KIND_LABEL[kindKey] ?? kindKey
  const encrypted = kindKey === "ENCRYPTED" || key.includes("Proc-Type: 4,ENCRYPTED")
  return { tone: "ok", text: encrypted ? `已识别 ${kind} 私钥,带口令保护,记得填写私钥口令` : `已识别 ${kind} 私钥` }
}

// ------------------------------------------------------------------ 结果

export type ResultTone = "ok" | "bad" | "muted"

export interface ResultHeadline {
  tone: ResultTone
  title: string
}

/** 终态的大标题;未到终态返回 null。环境检查不过时直接说出几项不过,比笼统的「未通过」更可行动。 */
export function resultHeadline(
  view: Pick<EnrollJobView, "state" | "error" | "assessment">,
  name: string,
): ResultHeadline | null {
  if (view.state === "done") return { tone: "ok", title: `${name.trim()} 已接入` }
  if (view.state === "cancelled") return { tone: "muted", title: "已取消接入" }
  if (view.state !== "failed") return null
  if (view.error === null) return { tone: "bad", title: "接入失败" }
  const failing = view.assessment?.items.filter((item) => gradeItem(item) === "FAIL").length ?? 0
  if (view.error.code === "env_blocked" && failing > 0) return { tone: "bad", title: `环境检查有 ${failing} 项不过` }
  return { tone: "bad", title: describeJobError(view.error).title }
}

export type ResultActionKind = "view_machine" | "retry" | "trust_host_key" | "reinstall" | "edit_form" | "close"
export type ActionEmphasis = "primary" | "secondary" | "danger"

export interface ResultAction {
  kind: ResultActionKind
  label: string
  emphasis: ActionEmphasis
  /** view_machine 跳转的目标 */
  machineId?: string
}

const ACTION_LABEL: Readonly<Record<ResultActionKind, string>> = {
  view_machine: "查看机器",
  retry: "重新检查并接入",
  trust_host_key: "信任新指纹并重试",
  // 省略号:点了不会立刻执行,先弹确认
  reinstall: "吊销并重装…",
  edit_form: "返回修改",
  close: "关闭",
}

function action(kind: ResultActionKind, emphasis: ActionEmphasis, machineId?: string): ResultAction {
  return machineId === undefined
    ? { kind, label: ACTION_LABEL[kind], emphasis }
    : { kind, label: ACTION_LABEL[kind], emphasis, machineId }
}

/** 失败时「下一步该点哪个」:能直接解决问题的动作做主按钮;没有直接解法就让用户回表单改。 */
function failurePrimary(view: Pick<EnrollJobView, "error">): ResultAction | null {
  if (view.error === null) return null
  const described = describeJobError(view.error)
  if (described.action === "retry") return action("retry", "primary")
  if (described.action === "trust_host_key") return action("trust_host_key", "primary")
  if (described.action === "view_machine") {
    const nodeId = nodeIdFromMessage(view.error.message)
    return nodeId === null ? null : action("view_machine", "primary", String(nodeId))
  }
  return null
}

/** 终态的动作,按「危险 -> 次要 -> 主要」排列(桌面从左到右,主按钮在最右);每个终态恰好一个主按钮。 */
export function resultActions(view: Pick<EnrollJobView, "state" | "error" | "node_id">): ResultAction[] {
  if (view.state === "done") {
    const close = action("close", view.node_id === null ? "primary" : "secondary")
    return view.node_id === null ? [close] : [close, action("view_machine", "primary", String(view.node_id))]
  }
  if (view.state === "cancelled") return [action("close", "secondary"), action("edit_form", "primary")]
  if (view.state !== "failed") return []
  const primary = failurePrimary(view)
  const reinstallable = view.error !== null && describeJobError(view.error).reinstallable
  return [
    ...(reinstallable ? [action("reinstall", "danger")] : []),
    action("close", "secondary"),
    ...(primary ? [action("edit_form", "secondary"), primary] : [action("edit_form", "primary")]),
  ]
}
