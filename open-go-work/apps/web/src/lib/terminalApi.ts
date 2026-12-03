/** ADR-015 项目终端 WS 客户端(/ws/terminal/{projectId})。
 *
 *  协议:首条 auth(key+初始 rows/cols) → 首帧 replay → output 增量;
 *  出站 input/resize/ping;bash 退出收 exit。
 *  断线自动退避重连(重连成功重新收 replay,画面不断档);
 *  key 走 localStorage,不进 URL 不落日志。
 */
import { getKey } from "@/lib/api"

export type TermPhase = "dialing" | "up" | "reconnecting" | "closed"

export interface TerminalSocketOptions {
  projectId: number
  onOutput: (data: string) => void
  onExit: (code: number | null) => void
  onPhase: (phase: TermPhase) => void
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

/** 建 WS 并管理重连;onPhase 告知 dialing→up→reconnecting→closed 全程。 */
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
    const socket = new WebSocket(`${proto}//${location.host}/ws/terminal/${opts.projectId}`)
    ws = socket
    socket.onopen = () => {
      socket.send(
        JSON.stringify({
          type: "auth",
          key: getKey(),
          rows: 24,
          cols: 80, // 视口尺寸由组件在 open 后立即 resize 修正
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
        if (m.data) opts.onOutput(m.data)
        if (m.type === "replay") {
          failures = 0
          opts.onPhase("up")
        }
      } else if (m.type === "exit") {
        opts.onExit(m.code ?? 0)
        closedByUser = true // bash 已退:不再重连,交组件收尾
        clearTimers()
        socket.close()
      }
      // pong / error:保持连接(error 仅鉴权与致命错,服务端随即关)
    }
    socket.onclose = () => {
      clearTimers()
      if (closedByUser) {
        opts.onPhase("closed")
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
