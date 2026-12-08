/** 会话(对话线)API 客户端。 */
import { getKey, NeedKeyError } from "@/lib/api"
import type { PlanItem } from "@/lib/plansApi"

export interface ChatSession {
  id: number
  project_id: number
  title: string
  cc_session_id?: string | null
  has_history: boolean
  model_alias: string | null
  /** 会话三模式:auto/plan/bypass;null = auto(docs/specs/2026-11-11-session-modes-design) */
  permission_mode: string | null
  is_current: boolean
  updated_at: string
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as T
}

async function post(url: string): Promise<Response> {
  const res = await fetch(url, { method: "POST", headers: { "X-Admin-Key": getKey() } })
  if (res.status === 401) throw new NeedKeyError()
  return res
}

/** 带 JSON body 的 POST:失败取 detail(404/409 业务原因在上游组织好人话)。 */
async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
    body: JSON.stringify(body),
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 时退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

/** 项目下会话列表(updated_at 倒序,is_current 为该项目当前线)。 */
export function fetchSessions(projectId: number): Promise<ChatSession[]> {
  return getJson<ChatSession[]>(`/api/projects/${projectId}/sessions`)
}

/** 新建对话线:只建不切,不动项目当前指针;返回新会话。 */
export async function createSession(projectId: number, title = ""): Promise<ChatSession> {
  const q = title ? `?title=${encodeURIComponent(title)}` : ""
  const res = await post(`/api/projects/${projectId}/sessions${q}`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as ChatSession
}

/** 改名/改会话模型/改会话模式:字段未传不动;null = 清除(跟随默认/回 auto)。 */
export async function patchSession(
  sessionId: number,
  body: {
    title?: string
    model_alias?: string | null
    permission_mode?: string | null
  }
): Promise<ChatSession> {
  const res = await fetch(`/api/sessions/${sessionId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
    body: JSON.stringify(body),
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as ChatSession
}

/** 切换项目的当前对话线(等价微信里 /会话 N)。 */
export async function selectSession(projectId: number, sessionId: number): Promise<void> {
  const res = await post(
    `/api/projects/${projectId}/sessions/${sessionId}/select`
  )
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** 删除对话线(全清):库行+消息流水+轮事件+CC 转录;忙线返回 409 detail。 */
export async function deleteSession(sessionId: number): Promise<void> {
  const res = await fetch(`/api/sessions/${sessionId}`, {
    method: "DELETE",
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 时退状态码 */
    }
    throw new Error(msg)
  }
}

/** 会话历史:读该线 CC 转录,无锚点/空历史返回 [];created_at 供 hover 时间。
 *  assistant 条目带 deliveries(IM 送达回执,时间就近对齐):有=走了微信,
 *  空=纯 Web 回复。 */
export interface HistoryMsg {
  role: string
  text: string
  ts?: string | null
  deliveries?: { channel: string; status: string; delivered_at?: string | null }[]
}

export function fetchSessionHistory(sessionId: number, limit = 60) {
  return getJson<HistoryMsg[]>(
    `/api/sessions/${sessionId}/history?limit=${limit}`
  )
}

/** 轮次视图(ADR-001 刀二):事件流组装——prompt 气泡/折叠步骤/回复+回执。
 *  返回 [] = legacy 会话(无事件),调用方回退转录路径。 */
export interface TurnStep {
  seq: number
  kind: "thinking" | "tool_use" | "tool_result" | string
  tool: string
  text: string
  payload: string
  /** 展示时区 ISO,毫秒 + 偏移(如 2026-12-09T00:57:55.389+08:00);旧服务端是「MM-DD HH:MM」 */
  at: string | null
  /** 条目类型(词汇表 v1,六类,服务端纯函数派生):file_change /
   *  command_execution / subagent / approval / search / other。
   *  P3 才消费(分级渲染),旧服务端不带回此字段。 */
  item_class?: string
  /** 调用与结果的配对 id:tool_use 的块 id / tool_result 的 tool_use_id;旧服务端不带回 */
  ref?: string
  /** 仅 tool_result:调用失败(块自报 is_error) */
  is_error?: boolean
}

/** P3 轮级 diff 汇总条目:该轮 file_change 步骤解析出的文件改动
 *  (服务端去重按出现序、封顶 50)。op 为规范操作名:
 *  Edit / Write / MultiEdit / NotebookEdit。 */
export interface ChangedFile {
  path: string
  op: string
  /** 每轮更改:本轮对该文件的增删行数(CC 补丁精确,历史轮按入参估算);旧服务端不带回 */
  added?: number
  removed?: number
  /** 不精确(补丁封顶、覆盖写入算不出删除等) */
  partial?: boolean
}

/** 统一 diff 的一个分块;起始行号 0 = 未知(历史调用按入参生成) */
export interface DiffHunk {
  old_start: number
  old_lines: number
  new_start: number
  new_lines: number
  lines: string[]
}

/** 每轮更改的单文件 diff(按需拉取) */
export interface TurnDiff {
  path: string
  hunks: DiffHunk[]
  partial: boolean
}

export interface TurnBlock {
  attachments?: string[]
  turn_no: number
  prompt: string
  /** 提问发出时刻(prompt 事件,ISO+08:00):user 气泡时间显示;旧轮无。 */
  prompt_at?: string | null
  steps: TurnStep[]
  /** P3 轮级 diff 汇总:无文件改动/旧轮/脏 payload 为空数组或不带回。 */
  changed_files?: ChangedFile[]
  reply: string
  reply_at: string | null
  duration_sec: number
  /** 消息级对账:该轮 result 回显的 user_message_uuids(吸收顺序);
   *  旧轮/未回显为空数组。P3 插队对账才消费。 */
  absorbed_uuids?: string[]
  /** P1 已并入标注:该轮提问被并进第 N 轮一起回答(回复挂在 N 轮的
   *  absorbed_uuids 上)——前端渲染「↩ 已并入第 N 轮」;未被并入为空。 */
  merged_into?: number | null
  deliveries: { channel: string; status: string; delivered_at?: string | null }[]
  /** 轮状态(服务端如实标注):running=此刻正被 CC 跑(全列表至多一块);
   *  queued=已收到、排队等前面的轮;done=其余(成功/失败/被停止/历史旧轮)。
   *  旧服务端不带回这个字段——调用方按事件推断。 */
  state?: "running" | "queued" | "done"
  /** 死轮甄别补了「已中断」回复(没有 error 步骤可认);旧服务端不带回 */
  interrupted?: boolean
}

export interface TurnsResponse {
  fingerprint: number // max(seq):单调递增,轮询比对用
  blocks: TurnBlock[]
  oldest_seq?: number | null // 本页最旧事件 seq(「加载更早」的翻页游标)
  has_more?: boolean // 还有更早的轮
  /** P1 失败闸门:error 终态后排队消息暂停自动喂入——前端画黄条+恢复入口;
   *  旧服务端不带回,视为未暂停。 */
  queue_paused?: boolean
}

export function fetchTurnDiff(sessionId: number, turnNo: number, path: string): Promise<TurnDiff> {
  return getJson<TurnDiff>(
    `/api/sessions/${sessionId}/turns/${turnNo}/diff?path=${encodeURIComponent(path)}`,
  )
}

export function fetchSessionTurns(sessionId: number, limit = 200, beforeSeq?: number) {
  const q = beforeSeq != null
    ? `limit=${limit}&before_seq=${beforeSeq}`
    : `limit=${limit}`
  return getJson<TurnsResponse>(`/api/sessions/${sessionId}/turns?${q}`)
}

/** P1 失败闸门恢复:清暂停标记,暂停期间积累的排队消息按序继续执行。
 *  409 = 该会话没有暂停中的排队消息(可能已恢复或池已回收)。 */
export function resumeQueue(
  sessionId: number,
): Promise<{ ok: boolean; message: string }> {
  return postJson(`/api/sessions/${sessionId}/queue/resume`, {})
}

// ---------------------------------------------------------------- P4 异步发送
/** /api/chat 出参:主路径受理即回(async_=true,reply 空、带 turn_no/msg_uuid/
 *  state,回复由轮询/WS 的事件账本带回);旧后端同步形态 async_ 缺省为 false、
 *  reply 有值——发版窗口的兼容路径仍按旧形态落位。 */
export interface ChatSendResult {
  reply: string
  duration_sec?: number
  plan_id?: number | null
  async_?: boolean
  turn_no?: number | null
  msg_uuid?: string | null
  state?: string | null
}

/** 发送消息:几百毫秒内返回受理句柄;急停经 signal 掐断本地请求。
 *  interrupt=true(Interrupt & send):忙会话打断转向——当前工作被放弃、
 *  上下文保留、本消息立即跑(Orca #55298:破坏性动作,入口须显式)。 */
export async function sendChat(
  body: {
    project_id: number
    text: string
    attachments?: string[]
    session_id?: number
    interrupt?: boolean
  },
  signal?: AbortSignal,
): Promise<ChatSendResult> {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
    body: JSON.stringify(body),
    signal,
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 时退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as ChatSendResult
}

/** 方案会话模式轮的待审方案(P4:plan_id 不再随发送返回,改经此口轮询挂卡)。
 *  全局唯一 pending(新方案顶掉旧的),无待审返回 null。 */
export async function fetchPendingPlan(): Promise<PlanItem | null> {
  const res = await fetch("/api/chat/pending-plan", {
    headers: { "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as PlanItem | null
}

// ---------------------------------------------------------------- P2 WS 推送
/** /ws/events 消息词汇表(2026-12-03):客户端连上后首条发 auth(浏览器
 *  WebSocket 带不了自定义 header;key 绝不进 URL query);服务端推
 *  turns(与 HTTP /turns 响应同构,前端一套解析)/ping/error。 */

export interface WsAuthMessage {
  type: "auth"
  key: string
  session: number
}

export interface WsTurnsMessage extends TurnsResponse {
  type: "turns"
}

export type WsClientMessage = WsAuthMessage | { type: "pong" }

export type WsServerMessage =
  | WsTurnsMessage
  | { type: "ping" }
  | { type: "error"; detail: string }

/** 回滚:anchorText 优先按消息文本定位截断点(轮号与转录天然可能错位——
 * 历史回填/compact 都会造成);404/409 detail=失败原因。 */
export function rewindSession(
  sessionId: number,
  turnNo: number,
  anchorText = ""
): Promise<{ ok: boolean; message: string }> {
  return postJson(`/api/sessions/${sessionId}/rewind`, {
    turn_no: turnNo,
    anchor_text: anchorText,
  })
}

export interface CcLink {
  alive: boolean // false = 无长链接(下条消息 --resume 冷启动)
  busy: boolean
  idle_sec: number
}

/** 当前会话与 CC 的长链接状态(ADR-004 池):5s 轮询的轻查询。 */
export function fetchCcLink(ccSessionId: string): Promise<CcLink> {
  return getJson<CcLink>(`/api/cc-link?cc=${encodeURIComponent(ccSessionId)}`)
}
