/** 执行指示行的任务来源:是什么渠道的任务就写什么渠道,不再一律写「微信任务」。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { channelLabel, imTaskText, pickImTask } from "../src/lib/imTask.ts"

test("should label known channels and fall back to plain IM for unknown ones", () => {
  assert.equal(channelLabel("feishu"), "飞书")
  assert.equal(channelLabel("dingtalk"), "钉钉")
  assert.equal(channelLabel("ilink"), "微信")
  assert.equal(channelLabel("wecom"), "IM")
  assert.equal(channelLabel(undefined), "微信") // 旧后端不带 channel:当时只有微信,保持原行为
})

test("should render the task line with its channel", () => {
  assert.equal(imTaskText({ text: "测试 你能做什么", channel: "feishu" }), "飞书任务:测试 你能做什么")
  assert.equal(imTaskText({ text: "查日志", channel: "ilink" }), "微信任务:查日志")
  assert.equal(imTaskText({ text: "查日志" }), "微信任务:查日志")
})

test("should pick the first running task that has text and keep its channel", () => {
  const picked = pickImTask([
    { text: "", channel: "ilink" },
    { text: "飞书那条", channel: "feishu" },
    { text: "微信那条", channel: "ilink" },
  ])
  assert.deepEqual(picked, { text: "飞书那条", channel: "feishu" })
})

test("should return null when nothing is running or no task has text", () => {
  assert.equal(pickImTask([]), null)
  assert.equal(pickImTask(undefined), null)
  assert.equal(pickImTask([{ text: "" }]), null)
})
