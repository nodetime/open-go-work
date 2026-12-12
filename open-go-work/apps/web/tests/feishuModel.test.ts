/** 飞书接入页的纯逻辑:连接态文案、扫码阶段文案、白名单 open_id 解析。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  connectionBadge,
  parseOpenIds,
  registerHint,
  scopeLabel,
  shouldPoll,
  validateCredentials,
  validateTargetAppId,
  voiceStatus,
  sttEnvSnippet,
  STT_PROVIDERS,
} from "../src/lib/feishuModel.ts"

test("should describe each connection state with a tone", () => {
  assert.deepEqual(connectionBadge(false, "stopped", ""), { label: "未接入", tone: "muted" })
  assert.deepEqual(connectionBadge(true, "connected", ""), { label: "已连接", tone: "ok" })
  assert.deepEqual(connectionBadge(true, "connecting", ""), { label: "连接中", tone: "warn" })
  assert.deepEqual(connectionBadge(true, "stopped", ""), { label: "未连接", tone: "warn" })
  assert.deepEqual(connectionBadge(true, "error", "app_id is invalid"), {
    label: "连接异常:app_id is invalid",
    tone: "bad",
  })
})

test("should give a short instruction for every registration state", () => {
  assert.match(registerHint({ state: "waiting", qr_url: "https://x", error: "" }), /扫一扫/)
  assert.match(registerHint({ state: "waiting", qr_url: null, error: "" }), /生成/)
  assert.match(registerHint({ state: "expired", qr_url: null, error: "二维码已过期,请重新生成" }), /过期/)
  assert.match(registerHint({ state: "denied", qr_url: null, error: "你在飞书里拒绝了授权" }), /拒绝/)
  assert.equal(registerHint({ state: "error", qr_url: null, error: "网络不通" }), "接入失败:网络不通")
  assert.equal(registerHint({ state: "idle", qr_url: null, error: "" }), "")
})

test("should poll only while waiting for a scan", () => {
  assert.equal(shouldPoll("waiting"), true)
  for (const s of ["idle", "bound", "expired", "denied", "error"]) assert.equal(shouldPoll(s), false)
})

test("should label the two group scopes", () => {
  assert.equal(scopeLabel("everyone"), "群里所有人")
  assert.equal(scopeLabel("allowlist"), "仅授权成员")
})

test("should split open ids on whitespace commas and newlines and dedupe", () => {
  assert.deepEqual(parseOpenIds("ou_a, ou_b\nou_a  ou_c\n\n"), { ids: ["ou_a", "ou_b", "ou_c"], invalid: [] })
})

test("should report every id that does not look like a feishu open id", () => {
  const r = parseOpenIds("ou_ok wxid_123 ou_ ok_user")
  assert.deepEqual(r.ids, ["ou_ok"])
  assert.deepEqual(r.invalid, ["wxid_123", "ou_", "ok_user"])
})

test("should return empty result for blank input", () => {
  assert.deepEqual(parseOpenIds("  \n "), { ids: [], invalid: [] })
})

test("should validate manual credentials before sending them", () => {
  const ok = { appId: "cli_a1b2c3d4e5f6g7h8", appSecret: "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE", ownerOpenId: "" }
  assert.equal(validateCredentials(ok), "")
  assert.equal(validateCredentials({ ...ok, ownerOpenId: "ou_abc" }), "")
  assert.match(validateCredentials({ ...ok, appId: "abc" }), /App ID/)
  assert.match(validateCredentials({ ...ok, appSecret: "short" }), /App Secret/)
  assert.match(validateCredentials({ ...ok, ownerOpenId: "wxid_1" }), /open_id/)
})

test("should trim pasted credentials", () => {
  const r = validateCredentials({ appId: "  cli_a1b2c3d4e5f6g7h8\n", appSecret: " Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE ", ownerOpenId: "" })
  assert.equal(r, "")
})

test("should accept an empty or well-formed target app id and reject junk", () => {
  assert.equal(validateTargetAppId(""), "")
  assert.equal(validateTargetAppId("  "), "")
  assert.equal(validateTargetAppId(" cli_a1b2c3d4e5f6g7h8 "), "")
  assert.match(validateTargetAppId("my-bot"), /cli_/)
})

test("should title each voice check state and only offer setup help when it is not ok", () => {
  assert.deepEqual(voiceStatus("ok"), { label: "语音识别可用", tone: "ok", needsSetup: false })
  assert.deepEqual(voiceStatus("quota"), { label: "飞书语音识别额度为 0", tone: "bad", needsSetup: true })
  assert.deepEqual(voiceStatus("permission"), { label: "缺少语音识别权限", tone: "warn", needsSetup: true })
  assert.deepEqual(voiceStatus("other"), { label: "语音识别暂不可用", tone: "bad", needsSetup: true })
})

test("should render a copyable env snippet for each third-party provider", () => {
  const groq = sttEnvSnippet(STT_PROVIDERS[0]!)
  assert.match(groq, /^OGW_STT_BASE_URL=https:\/\/api\.groq\.com\/openai\/v1$/m)
  assert.match(groq, /^OGW_STT_MODEL=whisper-large-v3$/m)
  assert.match(groq, /^OGW_STT_API_KEY=<你的 key>$/m)
  assert.ok(STT_PROVIDERS.length >= 3)
})
