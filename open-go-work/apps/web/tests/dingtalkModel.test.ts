/** 钉钉接入卡片的纯逻辑:扫码阶段文案、成员 ID 解析、手动凭证预检。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  dingtalkRegisterHint,
  parseStaffIds,
  shouldPollDingtalk,
  validateDingtalkCredentials,
} from "../src/lib/dingtalkModel.ts"

test("should give a short instruction for every registration state", () => {
  assert.match(dingtalkRegisterHint({ state: "waiting", qr_url: "https://x", error: "" }), /扫一扫/)
  assert.match(dingtalkRegisterHint({ state: "waiting", qr_url: null, error: "" }), /生成/)
  assert.match(dingtalkRegisterHint({ state: "expired", qr_url: null, error: "二维码已过期,请重新生成" }), /过期/)
  assert.match(dingtalkRegisterHint({ state: "failed", qr_url: null, error: "user rejected" }), /user rejected/)
  assert.equal(dingtalkRegisterHint({ state: "error", qr_url: null, error: "网络不通" }), "接入失败:网络不通")
  assert.equal(dingtalkRegisterHint({ state: "idle", qr_url: null, error: "" }), "")
})

test("should warn that the landing page may mention OpenClaw while waiting for a scan", () => {
  assert.match(dingtalkRegisterHint({ state: "waiting", qr_url: "https://x", error: "" }), /OpenClaw/)
})

test("should poll only while waiting", () => {
  assert.equal(shouldPollDingtalk("waiting"), true)
  for (const s of ["idle", "bound", "expired", "failed", "error"]) assert.equal(shouldPollDingtalk(s), false)
})

test("should split staff ids on whitespace commas and newlines and dedupe", () => {
  assert.deepEqual(parseStaffIds("s1, s2\ns1  s3\n\n"), { ids: ["s1", "s2", "s3"], invalid: [] })
})

test("should report ids with characters dingtalk never uses", () => {
  const r = parseStaffIds("ok_1 bad$$ 中文 a:b x".replace("bad$$", "bad!"))
  assert.deepEqual(r.ids, ["ok_1", "a:b", "x"])
  assert.deepEqual(r.invalid, ["bad!", "中文"])
})

test("should validate manual credentials before sending them", () => {
  const ok = { clientId: "dingexisting12345", clientSecret: "good-secret-value" }
  assert.equal(validateDingtalkCredentials(ok), "")
  assert.equal(validateDingtalkCredentials({ clientId: "  dingexisting12345 ", clientSecret: " good-secret-value " }), "")
  assert.match(validateDingtalkCredentials({ ...ok, clientId: "x" }), /Client ID/)
  assert.match(validateDingtalkCredentials({ ...ok, clientId: "bad id!" }), /Client ID/)
  assert.match(validateDingtalkCredentials({ ...ok, clientSecret: "short" }), /Client Secret/)
})
