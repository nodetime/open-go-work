/** ADR-015 终端 WS 客户端(项目 /ws/terminal/{id};机器级 /ws/machine-terminal/{id})。
 *
 *  协议:首条 auth(key+初始 rows/cols) → 首帧 replay → output 增量;
 *  出站 input/resize/ping;bash 退出收 exit;鉴权/致命错收 error 后关。
 *  断线自动退避重连(重连成功重新收 replay——组件收到 replay 先 reset
 *  再写,避免整段历史重复刷屏);error 帧不重连(评审 S5:错 key 的
 *  无限重连风暴要让用户看到原因)。
 *  key 走 localStorage,不进 URL 不落日志。
 */
import { getKey } from "@/lib/api"
import { terminalPath, type TerminalTarget } from "@/lib/terminalTarget"

export type TermPhase = "dialing" | "up" | "reconnecting" | "closed" | "error"

export interface TerminalSocketOptions {
  target: TerminalTarget
  rows: number // 初始视口尺寸:进 auth(连上即正确设窗,vim/htop 不闪)
  cols: number
  onOutput: (data: string, kind: "replay" | "output") => void
  onExit: (code: number | null) => void
  onPhase: (phase: TermPhase, detail?: string) => void
  onClose?: () => void
}

export interface TerminalSocket {
  send: (data: string) => void
  resize: (rows: number, cols: number) => void
  close: () => void
}

const PING_MS = 20000 // 客户端心跳:过 nginx 空闲超时
const RETRY_BASE_MS = 800
const RETRY_CAP_MS = 8000

/** 建 WS 并管理重连;onPhase 告知 dialing→up→reconnecting→closed/error 全程。 */
export function createTerminalSocket(opts: TerminalSocketOptions): TerminalSocket {
  let ws: WebSocket | null = null
  let closedByUser = false
  let failures = 0
  let pingTimer: number | null = null
  let retryTimer: number | null = null

  const clearTimers = () => {
    if (pingTimer != null) window.clearInterval(pingTimer)
    if (retryTimer != null) window.clearTimeout(retryTimer)
    pingTimer = null
    retryTimer = null
  }

  const dial = () => {
    if (closedByUser) return
    opts.onPhase(failures === 0 ? "dialing" : "reconnecting")
    const proto = location.protocol === "https:" ? "wss:" : "ws:"
    const socket = new WebSocket(`${proto}//${location.host}${terminalPath(opts.target)}`)
    ws = socket
    socket.onopen = () => {
      socket.send(
        JSON.stringify({
          type: "auth",
          key: getKey(),
          rows: opts.rows,
          cols: opts.cols,
        }),
      )
    }
    socket.onmessage = (ev) => {
      let m: { type?: string; data?: string; code?: number; detail?: string }
      try {
        m = JSON.parse(ev.data as string)
      } catch {
        return
      }
      if (m.type === "replay" || m.type === "output") {
        if (m.data) opts.onOutput(m.data, m.type)
        if (m.type === "replay") {
          failures = 0
          opts.onPhase("up")
        }
      } else if (m.type === "exit") {
        opts.onExit(m.code ?? 0)
        closedByUser = true // bash 已退:不再重连,交组件收尾
        clearTimers()
        socket.close()
      } else if (m.type === "error") {
        // 鉴权失败/项目不存在/致命错:服务端随即关——不再重连(评审 S5)
        closedByUser = true
        clearTimers()
        opts.onPhase("error", m.detail || "连接被拒")
        socket.close()
      }
      // pong:保活回执,无事可做
    }
    socket.onclose = () => {
      clearTimers()
      if (closedByUser) {
        if (ws === socket) opts.onPhase("closed")
        opts.onClose?.()
        return
      }
      failures += 1
      const delay = Math.min(RETRY_BASE_MS * 2 ** (failures - 1), RETRY_CAP_MS)
      retryTimer = window.setTimeout(dial, delay)
    }
    socket.onerror = () => {
      /* onclose 紧随,重连在那里统一处理 */
    }
    clearTimers()
    pingTimer = window.setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" }))
    }, PING_MS)
  }

  dial()

  return {
    send: (data) => {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "input", data }))
    },
    resize: (rows, cols) => {
      if (ws?.readyState === WebSocket.OPEN)
        ws.send(JSON.stringify({ type: "resize", rows, cols }))
    },
    close: () => {
      closedByUser = true
      clearTimers()
      ws?.close()
    },
  }
}
