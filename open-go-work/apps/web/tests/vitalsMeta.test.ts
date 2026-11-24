/** 命脉灯元数据用例(概览退役后灯位下沉左栏,纯函数随迁可测)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { vitalLamps } from "../src/features/vitals/meta.ts"

const okV = {
  wechat: "ok" as const,
  oss: { state: "ok" as const, detail: "bucket=xx" },
}

test("双绿:微信通道接单中、OSS 交付 ok", () => {
  const lamps = vitalLamps(okV)
  assert.equal(lamps.length, 2)
  assert.ok(lamps.every((l) => l.ok))
  assert.equal(lamps[0].key, "微信通道")
  assert.equal(lamps[0].note, "接单中")
})

test("微信断:红灯 + 离线备注", () => {
  const lamps = vitalLamps({ ...okV, wechat: "bad" })
  assert.equal(lamps[0].ok, false)
  assert.equal(lamps[0].note, "离线")
})

test("OSS 异态(以 invalid 为例):红灯 + 状态即备注", () => {
  const lamps = vitalLamps({ ...okV, oss: { state: "invalid", detail: "" } })
  assert.equal(lamps[1].ok, false)
  assert.equal(lamps[1].note, "invalid")
})

test("数据未到(null):全灰,不误报红", () => {
  const lamps = vitalLamps(null)
  assert.equal(lamps.length, 2)
  assert.equal(lamps[0].ok, false)
  assert.equal(lamps[1].note, "…")
})
