/** P2 WS 推送客户端的重连/降级状态机用例(2026-12-03):输入事件序列,
 * 输出动作序列。lib/chatSocket.ts 的 reduceSocket 是纯函数、零浏览器
 * 依赖,这里直测。跑法:npm test(node --test)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  POLL_FAST_MS,
  POLL_SLOW_MS,
  backoffDelayMs,
  initialSocketState,
  reduceSocket,
  type SocketEvent,
  type SocketState,
} from "../src/lib/chatSocket.ts"

/** 事件序列 → (终态, 动作序列):机器的「磁带回放」式断言。 */
function play(evs: SocketEvent[]): { state: SocketState; actions: string[] } {
  let st = initialSocketState()
  const actions: string[] = []
  for (const ev of evs) {
    const r = reduceSocket(st, ev)
    st = r.state
    for (const a of r.actions) {
      actions.push(
        a.kind === "poll"
          ? `poll:${a.ms}`
          : a.kind === "reconnect-after"
            ? `reconnect:${a.delayMs}`
            : a.kind,
      )
    }
  }
  return { state: st, actions }
}

test("启动即拨号,连上发鉴权,首条 turns 才降轮询档", () => {
  const { state, actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "turns" },
  ])
  assert.deepEqual(actions, ["dial", "send-auth", `poll:${POLL_SLOW_MS}`])
  assert.equal(state.healthy, true)
  assert.equal(state.phase, "up")
})

test("后续 turns 不重复发降档动作", () => {
  const { actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "turns" },
    { kind: "turns" },
    { kind: "turns" },
  ])
  assert.deepEqual(actions, ["dial", "send-auth", `poll:${POLL_SLOW_MS}`])
})

test("断线:轮询回 5s,掉线重连 1s 起", () => {
  const { state, actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "turns" },
    { kind: "closed" },
    { kind: "retry" },
  ])
  assert.deepEqual(actions, [
    "dial",
    "send-auth",
    `poll:${POLL_SLOW_MS}`,
    `poll:${POLL_FAST_MS}`,
    "drop-socket",
    "reconnect:1000",
    "dial",
  ])
  assert.equal(state.phase, "dialing")
  assert.equal(state.healthy, false)
})

test("连续断线指数退避 1/2/4/8/16,封顶 30s", () => {
  const delays: number[] = []
  let st = initialSocketState()
  for (let i = 0; i < 7; i++) {
    for (const ev of [{ kind: "start" } as const, { kind: "opened" } as const,
      { kind: "closed" } as const, { kind: "retry" } as const]) {
      const r = reduceSocket(st, ev)
      st = r.state
      for (const a of r.actions) {
        if (a.kind === "reconnect-after") delays.push(a.delayMs)
      }
    }
  }
  assert.deepEqual(delays, [1000, 2000, 4000, 8000, 16000, 30000, 30000])
})

test("连上并收到 turns 后退避清零:再断线仍从 1s 起", () => {
  const { actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "closed" },
    { kind: "retry" },
    { kind: "opened" },
    { kind: "turns" },
    { kind: "closed" },
  ])
  const reconnects = actions.filter((a) => a.startsWith("reconnect:"))
  assert.deepEqual(reconnects, ["reconnect:1000", "reconnect:1000"])
})

test("页面卸载/切会话:drop 不重连,之后再 start 可重新拨号", () => {
  const { state, actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "turns" },
    { kind: "stop" },
  ])
  assert.ok(actions.includes("drop-socket"))
  assert.ok(!actions.some((a) => a.startsWith("reconnect:")))
  assert.equal(state.phase, "idle")
  const again = play([{ kind: "stop" }, { kind: "start" }])
  assert.deepEqual(again.actions, ["drop-socket", "dial"])
})

test("静默 40s(watchdog)与断线同处置:回 5s + 退避重连", () => {
  const { actions } = play([
    { kind: "start" },
    { kind: "opened" },
    { kind: "turns" },
    { kind: "silent" },
  ])
  assert.deepEqual(actions.slice(-3), [
    `poll:${POLL_FAST_MS}`,
    "drop-socket",
    "reconnect:1000",
  ])
})

test("已在连接中再 start 不重复拨号;closed 后迟到的 opened 被忽略", () => {
  const up = play([{ kind: "start" }, { kind: "opened" }, { kind: "start" }])
  assert.deepEqual(up.actions, ["dial", "send-auth"])
  const late = play([{ kind: "start" }, { kind: "opened" }, { kind: "closed" }, { kind: "opened" }])
  assert.ok(!late.actions.slice(3).includes("send-auth"))
  assert.equal(late.state.phase, "waiting")
})

test("未连上就断(拨号失败):不走降档动作,仍安排重连", () => {
  const { actions } = play([{ kind: "start" }, { kind: "closed" }])
  assert.deepEqual(actions, ["dial", "drop-socket", "reconnect:1000"])
  assert.ok(!actions.some((a) => a.startsWith("poll:")))
})

test("退避函数:档位至少 1,封顶 30s", () => {
  assert.equal(backoffDelayMs(1), 1000)
  assert.equal(backoffDelayMs(4), 8000)
  assert.equal(backoffDelayMs(5), 16000)
  assert.equal(backoffDelayMs(6), 30000)
  assert.equal(backoffDelayMs(99), 30000)
  assert.equal(backoffDelayMs(0), 1000)
})
