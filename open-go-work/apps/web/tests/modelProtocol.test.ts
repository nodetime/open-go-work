/** modelProtocol(协议 ⇄ litellm_model)测试:node --test。 */
import test from "node:test"
import assert from "node:assert/strict"
import {
  DEFAULT_PROTOCOL,
  PROTOCOLS,
  joinModel,
  protocolOf,
  splitModel,
  type ModelProtocol,
} from "../src/lib/modelProtocol.ts"

// ---------------- 协议表本身 ----------------

test("恰好三种协议,与用户确认的一致", () => {
  assert.deepEqual(
    PROTOCOLS.map((p) => p.label),
    ["Anthropic Messages", "OpenAI Chat Completions", "OpenAI Responses"],
  )
})

test("每种协议的前缀互不为对方的歧义前缀:openai/responses/ 比 openai/ 长", () => {
  const openai = protocolOf("openai")!
  const responses = protocolOf("openai-responses")!
  assert.ok(responses.prefix.length > openai.prefix.length, "反解靠最长优先,长度关系不能反")
})

test("默认协议是 anthropic(线上现有模型清一色 Anthropic 兼容端点)", () => {
  assert.equal(DEFAULT_PROTOCOL, "anthropic")
})

// ---------------- 拼接 joinModel ----------------

test("三种协议各自的拼接结果(与线上实际存储的字符串逐字一致)", () => {
  assert.equal(joinModel("anthropic", "glm-5.4"), "anthropic/glm-5.4")
  assert.equal(joinModel("openai", "deepseek-v4-pro"), "openai/deepseek-v4-pro")
  assert.equal(joinModel("openai-responses", "gpt-5.2"), "openai/responses/gpt-5.2")
})

test("拼接去掉模型 ID 首尾空白", () => {
  assert.equal(joinModel("anthropic", "  glm-5.4 \n"), "anthropic/glm-5.4")
})

test("模型 ID 为空 → 空串(交给必填校验,不产生 'anthropic/' 这种残串)", () => {
  assert.equal(joinModel("anthropic", ""), "")
  assert.equal(joinModel("anthropic", "   "), "")
  assert.equal(joinModel("openai-responses", ""), "")
})

test("模型 ID 自带斜杠时原样保留(部分厂商的 ID 形如 vendor/model)", () => {
  assert.equal(joinModel("openai", "anthropic/claude-sonnet-4"), "openai/anthropic/claude-sonnet-4")
})

// ---------------- 反解 splitModel ----------------

test("三种协议都能从整串反解回协议 + 模型 ID", () => {
  assert.deepEqual(splitModel("anthropic/glm-5.4"), { protocol: "anthropic", modelId: "glm-5.4", recognized: true })
  assert.deepEqual(splitModel("openai/deepseek-v4-pro"), { protocol: "openai", modelId: "deepseek-v4-pro", recognized: true })
  assert.deepEqual(splitModel("openai/responses/gpt-5.2"), { protocol: "openai-responses", modelId: "gpt-5.2", recognized: true })
})

test("最长优先:openai/responses/x 不能被拆成 openai + 'responses/x'", () => {
  const r = splitModel("openai/responses/gpt-5.2")
  assert.equal(r.protocol, "openai-responses")
  assert.equal(r.modelId, "gpt-5.2") // 不是 "responses/gpt-5.2"
})

test("反解去掉首尾空白", () => {
  assert.deepEqual(splitModel("  anthropic/glm-5.4  "), { protocol: "anthropic", modelId: "glm-5.4", recognized: true })
})

test("线上现有 5 个模型:全部识别为 anthropic,模型 ID 正确", () => {
  const live = [
    ["anthropic/glm-5.3", "glm-5.3"],
    ["anthropic/glm-5.3-flash", "glm-5.3-flash"],
    ["anthropic/glm-5.4", "glm-5.4"],
    ["anthropic/deepseek-flash", "deepseek-flash"],
    ["anthropic/deepseek-v4-pro", "deepseek-v4-pro"],
  ]
  for (const [raw, id] of live) {
    const r = splitModel(raw)
    assert.equal(r.recognized, true, raw)
    assert.equal(r.protocol, "anthropic", raw)
    assert.equal(r.modelId, id, raw)
  }
})

test("认不出的写法:recognized=false,原串完整放进 modelId 不丢数据", () => {
  for (const raw of ["glm-5.4", "somevendor/glm-5.4", "responses/glm-5.4", "anthropic", "openai"]) {
    const r = splitModel(raw)
    assert.equal(r.recognized, false, raw)
    assert.equal(r.modelId, raw, `${raw} 的原串必须原样保留在 modelId`)
  }
})

test("空值/undefined/null → 空模型 ID,未识别", () => {
  for (const raw of ["", "   ", undefined, null]) {
    const r = splitModel(raw)
    assert.equal(r.modelId, "")
    assert.equal(r.recognized, false)
    assert.equal(r.protocol, DEFAULT_PROTOCOL)
  }
})

test("只有前缀没有模型 ID(如 'anthropic/'):算识别出协议,模型 ID 为空", () => {
  const r = splitModel("anthropic/")
  assert.deepEqual(r, { protocol: "anthropic", modelId: "", recognized: true })
})

// ---------------- 往返:拆开再拼回,必须与原串一致 ----------------

test("往返一致:凡是识别成功的整串,split 后 join 回去逐字不变", () => {
  for (const p of PROTOCOLS) {
    for (const id of ["glm-5.4", "deepseek-v4-pro", "vendor/model", "a/b/c"]) {
      const raw = `${p.prefix}${id}`
      const r = splitModel(raw)
      assert.equal(joinModel(r.protocol, r.modelId), raw, raw)
    }
  }
})

test("用户在模型 ID 栏重复填了整串:不会双重前缀由 UI 层处理,此处只保证不静默改写", () => {
  // splitModel("openai/openai/x") -> openai + "openai/x";join 回去仍是原串,不丢不重写
  const r = splitModel("openai/openai/x")
  assert.equal(joinModel(r.protocol, r.modelId), "openai/openai/x")
})

// ---------------- protocolOf ----------------

test("protocolOf 按值查选项,未知值给 undefined", () => {
  assert.equal(protocolOf("anthropic")?.endpoint, "/v1/messages")
  assert.equal(protocolOf("openai")?.endpoint, "/chat/completions")
  assert.equal(protocolOf("openai-responses")?.endpoint, "/v1/responses")
  assert.equal(protocolOf("nope" as ModelProtocol), undefined)
  assert.equal(protocolOf(undefined), undefined)
})

test("OpenAI Responses 带上游支持提示;另两种没有(现有模型在用,已实测)", () => {
  assert.notEqual(protocolOf("openai-responses")!.note, "")
  assert.equal(protocolOf("anthropic")!.note, "")
  assert.equal(protocolOf("openai")!.note, "")
})

// ---------------- 列表短名 ----------------

test("三种协议的短名互不相同,且不靠从全称切字符串得来", () => {
  // 实案:早期用正则从全称里切,把 "Anthropic Messages" 切成了语义不清的 "Messages"
  const shorts = PROTOCOLS.map((p) => p.short)
  assert.deepEqual(shorts, ["Anthropic", "OpenAI", "Responses"])
  assert.equal(new Set(shorts).size, 3, "短名必须互不相同,否则列表标签分不清")
  for (const p of PROTOCOLS) assert.ok(p.short.length <= 12, `${p.short} 太长,塞进表格会挤`)
})
