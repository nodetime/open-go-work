/** P2 WS 推送客户端(/ws/events,2026-12-03):把执行中的过程从 5 秒一跳
 *  变亚秒。两件东西:
 *
 *  - reduceSocket:重连/降级状态机,纯函数(输入事件,输出动作)——
 *    tests/chatSocket.test.ts 直测,不碰浏览器 API;
 *  - createChatSocket:薄执行壳,把动作落到真 WebSocket 与定时器上。
 *
 *  本模块只 type-import sessionsApi(运行时零依赖,node --test 可直跑);
 *  管理密钥经 getKey 注入,不落日志不打印。
 */
import type { WsClientMessage, WsServerMessage, WsTurnsMessage } from "./sessionsApi"

/** WS 未连上/断开时的轮询间隔(维持现状)。 */
export const POLL_FAST_MS = 5000
/** WS 健康(收到过至少一条 turns)后的兜底轮询间隔(60s,2026-12-11
 *  网络 20 倍提档):服务端无事件的
 *  改判(死轮甄别、冷启动宽限到期)仍靠它补,不需要 5s 那么密。 */
export const POLL_SLOW_MS = 60000
/** 客户端判线阈值:这么久没收到任何消息(含 ping)视为断线,走重连。 */
export const WATCHDOG_MS = 40000
const RETRY_CAP_MS = 30000
const WATCHDOG_CHECK_MS = 5000

export type SocketPhase = "idle" | "dialing" | "up" | "waiting"

export interface SocketState {
  phase: SocketPhase
  /** 已收到至少一条 turns:轮询降档的前提(连上≠健康)。 */
  healthy: boolean
  /** 连续断线次数(退避档位;收到 turns 清零)。 */
  failures: number
  /** 当前生效的轮询间隔:动作只在变化时发。 */
  pollMs: number
}

export type SocketEvent =
  | { kind: "start" } // 外部要求连接(会话选定/挂载)
  | { kind: "stop" } // 外部要求关闭(切会话/卸载):不重连
  | { kind: "opened" } // WebSocket open
  | { kind: "turns" } // 收到 turns 推送
  | { kind: "closed" } // 连接断开(任何来源)
  | { kind: "retry" } // 退避计时到点
  | { kind: "silent" } // 40s 没收到任何消息(watchdog)

export type SocketAction =
  | { kind: "dial" } // 发起新连接
  | { kind: "send-auth" } // 连上后发首条鉴权消息
  | { kind: "poll"; ms: number } // 轮询间隔切换
  | { kind: "drop-socket" } // 关掉当前连接(重连前/停用时)
  | { kind: "reconnect-after"; delayMs: number } // 安排重连

export function initialSocketState(): SocketState {
  return { phase: "idle", healthy: false, failures: 0, pollMs: POLL_FAST_MS }
}

/** 指数退避:1s/2s/4s/8s/16s… 封顶 30s(failures < 1 按第 1 档)。 */
export function backoffDelayMs(failures: number): number {
  return Math.min(1000 * 2 ** (Math.max(1, failures) - 1), RETRY_CAP_MS)
}

export function reduceSocket(
  state: SocketState,
  ev: SocketEvent,
): { state: SocketState; actions: SocketAction[] } {
  switch (ev.kind) {
    case "start":
      if (state.phase === "dialing" || state.phase === "up") {
        return { state, actions: [] } // 已在连接:不重复拨号
      }
      return { state: { ...state, phase: "dialing" }, actions: [{ kind: "dial" }] }
    case "opened":
      if (state.phase !== "dialing") return { state, actions: [] }
      return { state: { ...state, phase: "up" }, actions: [{ kind: "send-auth" }] }
    case "turns": {
      if (state.phase !== "up") return { state, actions: [] }
      if (state.healthy) return { state: { ...state, failures: 0 }, actions: [] }
      return {
        state: { phase: "up", healthy: true, failures: 0, pollMs: POLL_SLOW_MS },
        actions: [{ kind: "poll", ms: POLL_SLOW_MS }],
      }
    }
    case "closed":
    case "silent": {
      if (state.phase !== "up" && state.phase !== "dialing") return { state, actions: [] }
      const failures = state.failures + 1
      const actions: SocketAction[] = []
      if (state.pollMs !== POLL_FAST_MS) actions.push({ kind: "poll", ms: POLL_FAST_MS })
      actions.push({ kind: "drop-socket" })
      actions.push({ kind: "reconnect-after", delayMs: backoffDelayMs(failures) })
      return {
        state: { phase: "waiting", healthy: false, failures, pollMs: POLL_FAST_MS },
        actions,
      }
    }
    case "retry":
      if (state.phase !== "waiting") return { state, actions: [] }
      return { state: { ...state, phase: "dialing" }, actions: [{ kind: "dial" }] }
    case "stop": {
      const actions: SocketAction[] = []
      if (state.pollMs !== POLL_FAST_MS) actions.push({ kind: "poll", ms: POLL_FAST_MS })
      actions.push({ kind: "drop-socket" })
      return {
        state: { phase: "idle", healthy: false, failures: 0, pollMs: POLL_FAST_MS },
        actions,
      }
    }
  }
}

export interface ChatSocketOpts {
  session: number
  /** localStorage 管理密钥的读法(注入:本模块不碰存储)。 */
  getKey: () => string
  onTurns: (msg: WsTurnsMessage) => void
  /** 轮询间隔切换(只在变化时回调)。 */
  onPollMs: (ms: number) => void
}

export interface ChatSocket {
  close: () => void
}

/** 同源推导 WS 地址:页面 https → wss,其余 ws(与 fetch 相对路径同前提)。 */
function wsUrl(): string {
  const proto = location.protocol === "https:" ? "wss:" : "ws:"
  return `${proto}//${location.host}/ws/events`
}

export function createChatSocket(opts: ChatSocketOpts): ChatSocket {
  let state = initialSocketState()
  let ws: WebSocket | null = null
  let retryTimer = 0
  let lastMsgAt = 0
  const watchdog = setInterval(() => {
    if (ws != null && Date.now() - lastMsgAt > WATCHDOG_MS) {
      dispatch({ kind: "silent" }) // 传输层僵死:按断线处置(动作里会强制关)
    }
  }, WATCHDOG_CHECK_MS)

  const send = (msg: WsClientMessage) => {
    try {
      ws?.send(JSON.stringify(msg))
    } catch {
      /* 发送失败交给 onclose/watchdog 收口 */
    }
  }

  const dial = () => {
    // 迟到的旧 socket 回调不得误伤新连接:回调里都先认人(ws === sock)
    const sock: WebSocket = new WebSocket(wsUrl())
    ws = sock
    sock.onopen = () => {
      if (ws !== sock) return
      lastMsgAt = Date.now()
      dispatch({ kind: "opened" })
    }
    sock.onmessage = (e) => {
      if (ws !== sock) return
      lastMsgAt = Date.now()
      let msg: WsServerMessage
      try {
        msg = JSON.parse(String(e.data)) as WsServerMessage
      } catch {
        return
      }
      if (msg?.type === "turns") {
        dispatch({ kind: "turns" })
        opts.onTurns(msg)
      } else if (msg?.type === "ping") {
        send({ type: "pong" }) // 不回也不断:TCP 层保活,这里只为对齐心跳
      }
      // error(如 unauthorized):服务端随后必 close,交给 closed 事件重连
    }
    sock.onclose = () => {
      if (ws !== sock) return
      ws = null
      dispatch({ kind: "closed" })
    }
    sock.onerror = () => {} // 浏览器在 onerror 后总会补 onclose
  }

  const run = (actions: SocketAction[]) => {
    for (const a of actions) {
      if (a.kind === "dial") dial()
      else if (a.kind === "send-auth") {
        send({ type: "auth", key: opts.getKey(), session: opts.session })
      } else if (a.kind === "poll") opts.onPollMs(a.ms)
      else if (a.kind === "drop-socket") {
        const sock = ws
        ws = null
        try {
          sock?.close()
        } catch {
          /* 已断开的 socket close 抛错可忽略 */
        }
      } else if (a.kind === "reconnect-after") {
        window.clearTimeout(retryTimer)
        retryTimer = window.setTimeout(
          () => dispatch({ kind: "retry" }),
          a.delayMs,
        )
      }
    }
  }

  const dispatch = (ev: SocketEvent) => {
    const r = reduceSocket(state, ev)
    state = r.state
    run(r.actions)
  }

  dispatch({ kind: "start" })
  return {
    close: () => {
      dispatch({ kind: "stop" })
      window.clearTimeout(retryTimer)
      clearInterval(watchdog)
    },
  }
}
