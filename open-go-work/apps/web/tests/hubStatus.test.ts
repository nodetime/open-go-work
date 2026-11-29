/** 设置首页「实时状态」映射用例(IA 七 2026-11-30):模型行与账号行的纯函数,
 *  lib/hubStatus.ts 不 import React,这里直测。跑法:npm test(node --test)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { accountHubStatus, modelHubStatus } from "../src/lib/hubStatus.ts"

const GREEN = "var(--primary)"
const AMBER = "var(--accent)"
const RED = "var(--destructive)"
const GRAY = "var(--muted-foreground)"

/** 造一份模型目录响应:n 条模型 + 指定网关状态。 */
function models(state: string, n = 3) {
  return {
    gateway: { state, port: 4000 },
    models: Array.from({ length: n }, (_, i) => ({
      id: i + 1,
      alias: `m${i}`,
      litellm_model: `anthropic/m${i}`,
      base_url: "",
      has_key: false,
      is_default: false,
      is_vision: false,
      enabled: true,
      remark: "",
    })),
  }
}

/** 造一份通道状态(只关心 state,其余字段照形状填)。 */
function status(state: string) {
  return {
    state,
    logged_in: state === "running",
    qrcode_url: null,
    last_error: null,
    last_message_at: null,
    stats: { received: 0, replied: 0, failed: 0 },
    queue_size: 0,
    uptime_sec: 0,
  }
}

test("模型行:网关四种状态 × 有模型——文案与灯色", () => {
  assert.deepEqual(modelHubStatus(models("running")), { dot: GREEN, text: "网关运行中 · 3 个" })
  assert.deepEqual(modelHubStatus(models("starting")), { dot: AMBER, text: "网关启动中 · 3 个" })
  assert.deepEqual(modelHubStatus(models("failed")), { dot: RED, text: "网关故障 · 3 个" })
  assert.deepEqual(modelHubStatus(models("off")), { dot: GRAY, text: "网关未启用 · 3 个" })
})

test("模型行:数字跟着目录条数走", () => {
  assert.equal(modelHubStatus(models("running", 1))?.text, "网关运行中 · 1 个")
  assert.equal(modelHubStatus(models("off", 12))?.text, "网关未启用 · 12 个")
})

test("模型行:一个模型都没有时只显示「还没有模型」,不管网关什么状态", () => {
  for (const s of ["running", "starting", "failed", "off"]) {
    assert.deepEqual(modelHubStatus(models(s, 0)), { dot: GRAY, text: "还没有模型" }, s)
  }
})

test("模型行:数据未回来(null)给 null——首页留空,不显示「…」或假数据", () => {
  assert.equal(modelHubStatus(null), null)
})

test("模型行:后端冒出未知网关状态不炸 UI——灰点 + 原样状态", () => {
  const r = modelHubStatus(models("quantum"))
  assert.equal(r?.dot, GRAY)
  assert.match(r?.text ?? "", /quantum/)
  assert.match(r?.text ?? "", /3 个/)
})

test("模型行:gateway 字段缺失按未启用处理(与模型页 gatewayInfo 同口径)", () => {
  const r = modelHubStatus({ ...models("running"), gateway: undefined })
  assert.deepEqual(r, { dot: GRAY, text: "网关未启用 · 3 个" })
})

test("账号行:running = 微信在线(松绿)", () => {
  assert.deepEqual(accountHubStatus(status("running")), { dot: GREEN, text: "微信在线" })
})

test("账号行:其余状态一律 微信离线(红)", () => {
  for (const s of ["init", "login_wait", "login_scanned", "stopped", "error", ""]) {
    assert.deepEqual(accountHubStatus(status(s)), { dot: RED, text: "微信离线" }, s)
  }
})

test("账号行:status 未回来给 null", () => {
  assert.equal(accountHubStatus(null), null)
})
