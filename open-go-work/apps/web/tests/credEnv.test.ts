/** 环境变量名输入:规整与预检(服务端校验才是权威,这里只提前拦明显错误)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { ENV_SUGGESTIONS, finalizeEnvInput, normalizeEnvInput, validateEnvKey } from "../src/lib/credEnv.ts"

test("should uppercase and turn separators into underscores while typing", () => {
  assert.equal(normalizeEnvInput("ogw_stt_api_key"), "OGW_STT_API_KEY")
  assert.equal(normalizeEnvInput("my key-name"), "MY_KEY_NAME")
  assert.equal(normalizeEnvInput("  groq.api.key"), "GROQ_API_KEY")
})

test("should keep a trailing separator while typing but strip it on submit", () => {
  assert.equal(normalizeEnvInput("my "), "MY_") // 输入到一半,空格要保留成下划线
  assert.equal(normalizeEnvInput("my key"), "MY_KEY")
  assert.equal(finalizeEnvInput("  groq.api.key "), "GROQ_API_KEY")
  assert.equal(finalizeEnvInput("__x__"), "X")
})

test("should drop characters that can never be part of an env var name", () => {
  assert.equal(normalizeEnvInput("键KEY$!"), "KEY")
  assert.equal(normalizeEnvInput(""), "")
})

test("should treat blank as valid because the system will generate one", () => {
  assert.equal(validateEnvKey(""), "")
  assert.equal(validateEnvKey("   "), "")
})

test("should accept conventional names and reject malformed ones", () => {
  assert.equal(validateEnvKey("OGW_STT_API_KEY"), "")
  assert.equal(validateEnvKey("A1"), "")
  assert.match(validateEnvKey("1ABC"), /字母开头/)
  assert.match(validateEnvKey("A"), /2~64/)
  assert.match(validateEnvKey("X".repeat(65)), /2~64/)
  assert.match(validateEnvKey("lower"), /大写/)
})

test("should ship the three voice-recognition names as suggestions", () => {
  const keys = ENV_SUGGESTIONS.map((s) => s.env_key)
  assert.deepEqual(keys, ["OGW_STT_BASE_URL", "OGW_STT_API_KEY", "OGW_STT_MODEL"])
  for (const s of ENV_SUGGESTIONS) assert.equal(validateEnvKey(s.env_key), "")
})
