/** 自定义凭证测活配置的前端预检与预设(服务端还会再校验并做 SSRF 防护)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { emptyProbe, PROBE_PRESETS, toProbePayload, validateProbeDraft } from "../src/lib/credProbe.ts"

test("should treat an empty url as no probe at all", () => {
  assert.equal(toProbePayload(emptyProbe()), null)
  assert.equal(toProbePayload({ ...emptyProbe(), url: "   " }), null)
  assert.equal(validateProbeDraft(emptyProbe()), "")
})

test("should build a trimmed payload and drop auth_name for bearer", () => {
  const p = toProbePayload({ url: " https://api.example.com/v1/models ", method: "GET", auth: "bearer", auth_name: "ignored" })
  assert.deepEqual(p, { url: "https://api.example.com/v1/models", method: "GET", auth: "bearer", auth_name: "" })
})

test("should keep auth_name for header, query and cookie styles", () => {
  const p = toProbePayload({ url: "https://a.example.com/x", method: "POST", auth: "header", auth_name: " X-Api-Key " })
  assert.deepEqual(p, { url: "https://a.example.com/x", method: "POST", auth: "header", auth_name: "X-Api-Key" })
})

test("should reject non-https urls and bad auth names before submitting", () => {
  const base = { ...emptyProbe(), url: "https://a.example.com/x" }
  assert.equal(validateProbeDraft(base), "")
  assert.match(validateProbeDraft({ ...base, url: "http://a.example.com/x" }), /https/)
  assert.match(validateProbeDraft({ ...base, url: "a.example.com" }), /https/)
  assert.match(validateProbeDraft({ ...base, auth: "header", auth_name: "" }), /名/)
  assert.match(validateProbeDraft({ ...base, auth: "query", auth_name: "bad name!" }), /名/)
  assert.equal(validateProbeDraft({ ...base, auth: "cookie", auth_name: "z_c0" }), "")
})

test("should ship presets that are valid on their own", () => {
  assert.ok(PROBE_PRESETS.length >= 3)
  for (const p of PROBE_PRESETS) {
    assert.equal(validateProbeDraft(p.probe), "", p.name)
    assert.equal(p.probe.auth, "bearer")
  }
})
