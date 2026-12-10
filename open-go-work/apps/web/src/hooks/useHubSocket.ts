/** 全局枢纽 WS(/ws/hub,2026-12-11 网络 20 倍):后端 status/im-busy/
 *  approvals 指纹一变即推 {"type":"hub"}(不带数据)——这里收到后派发
 *  window 事件 ogw:hub-change,各轮询点立即拉一拍(HTTP 拉,同构复用);
 *  秒级轮询全部退位成 60s 对账兜底。
 *
 *  执行壳极简(重连退避 1s→2s→…→15s 封顶,收到消息即重置):枢纽通知
 *  丢了也有对账轮询兜底,不值得上完整状态机(chatSocket 那套是会话
 *  数据主通道,这里只是触发器)。 */
import { useEffect } from "react"
import { getKey } from "@/lib/api"

export const HUB_CHANGE_EVENT = "ogw:hub-change"

export function useHubSocket() {
  useEffect(() => {
    let ws: WebSocket | null = null
    let retryMs = 1000
    let retryTimer = 0
    let stopped = false

    const connect = () => {
      if (stopped) return
      const proto = location.protocol === "https:" ? "wss" : "ws"
      ws = new WebSocket(`${proto}://${location.host}/ws/hub`)
      ws.onopen = () => {
        ws?.send(JSON.stringify({ type: "auth", key: getKey() }))
        retryMs = 1000
      }
      ws.onmessage = (ev) => {
        try {
          const m = JSON.parse(ev.data) as { type?: string }
          if (m?.type === "hub") {
            window.dispatchEvent(new CustomEvent(HUB_CHANGE_EVENT))
          }
        } catch {
          /* 非 JSON 消息忽略 */
        }
      }
      ws.onclose = () => {
        if (stopped) return
        retryTimer = window.setTimeout(connect, retryMs)
        retryMs = Math.min(retryMs * 2, 15000)
      }
      ws.onerror = () => ws?.close()
    }
    connect()
    return () => {
      stopped = true
      window.clearTimeout(retryTimer)
      ws?.close()
    }
  }, [])
}

/** 订阅枢纽变化(消费点用):收到即调 fn。返回退订函数。 */
export function onHubChange(fn: () => void): () => void {
  window.addEventListener(HUB_CHANGE_EVENT, fn)
  return () => window.removeEventListener(HUB_CHANGE_EVENT, fn)
}
