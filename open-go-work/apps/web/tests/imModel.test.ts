/** IM 页纯逻辑:渠道/会话类型文案、会话标题、筛选与计数。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  channelCounts,
  channelLabel as imChannelLabel,
  endpointTitle,
  filterEndpoints,
  kindLabel,
  projectLabel,
  type ImEndpoint,
} from "../src/lib/imModel.ts"

const ep = (over: Partial<ImEndpoint>): ImEndpoint => ({
  sender: "dingtalk:g:cidABCDEFGHIJKLMNOP",
  channel: "dingtalk",
  kind: "group",
  display_name: "研发群",
  project: { id: 1, name: "官网" },
  last_active: "2026-12-12 10:00",
  ...over,
})

test("should label channels and fall back to the raw key for unknown ones", () => {
  assert.equal(imChannelLabel("ilink"), "微信")
  assert.equal(imChannelLabel("feishu"), "飞书")
  assert.equal(imChannelLabel("dingtalk"), "钉钉")
  assert.equal(imChannelLabel("wework"), "wework")
})

test("should label conversation kinds and keep unknown honest", () => {
  assert.equal(kindLabel("p2p"), "单聊")
  assert.equal(kindLabel("group"), "群聊")
  assert.equal(kindLabel(""), "会话")
})

test("should title an endpoint by name, else by a shortened id without the channel prefix", () => {
  assert.equal(endpointTitle(ep({})), "研发群")
  assert.equal(endpointTitle(ep({ display_name: "" })), "cidABCDEFGHI…")
  assert.equal(endpointTitle(ep({ display_name: "", sender: "wxid_a" })), "wxid_a")
  assert.equal(endpointTitle(ep({ display_name: "  ", sender: "feishu:oc_1" })), "oc_1")
})

test("should show an explicit placeholder when no project is pointed at", () => {
  assert.equal(projectLabel(ep({})), "官网")
  assert.equal(projectLabel(ep({ project: null })), "未指定")
  assert.equal(projectLabel(ep({ project: { id: 9, name: "" } })), "#9")
})

test("should filter by channel and by text over title, project and id", () => {
  const list = [
    ep({}),
    ep({ sender: "feishu:oc_1", channel: "feishu", kind: "", display_name: "", project: null }),
    ep({ sender: "wxid_a", channel: "ilink", kind: "p2p", display_name: "老王", project: { id: 2, name: "博客" } }),
  ]
  assert.equal(filterEndpoints(list, "all", "").length, 3)
  assert.deepEqual(filterEndpoints(list, "feishu", "").map((e) => e.sender), ["feishu:oc_1"])
  assert.deepEqual(filterEndpoints(list, "all", "博客").map((e) => e.sender), ["wxid_a"])
  assert.deepEqual(filterEndpoints(list, "all", "老王").map((e) => e.sender), ["wxid_a"])
  assert.deepEqual(filterEndpoints(list, "all", "OC_1").map((e) => e.sender), ["feishu:oc_1"])
  assert.deepEqual(filterEndpoints(list, "dingtalk", "老王"), [])
})

test("should count endpoints per channel with an all bucket", () => {
  const list = [ep({}), ep({ sender: "dingtalk:u:s1", kind: "p2p" }), ep({ sender: "wxid_a", channel: "ilink" })]
  assert.deepEqual(channelCounts(list), { all: 3, ilink: 1, dingtalk: 2 })
})

import { channelSummaries } from "../src/lib/imModel.ts"

test("should summarize each channel as one line with a tone", () => {
  const s = channelSummaries({
    wechatRunning: false,
    feishu: { bound: true, connection: "connected", connection_error: "" },
    dingtalk: { bound: false, connection: "stopped", connection_error: "" },
  })
  assert.deepEqual(s.map((x) => x.key), ["ilink", "feishu", "dingtalk"])
  assert.deepEqual(s[0], { key: "ilink", label: "微信", text: "未绑定或离线", tone: "warn" })
  assert.deepEqual(s[1], { key: "feishu", label: "飞书", text: "已连接", tone: "ok" })
  assert.deepEqual(s[2], { key: "dingtalk", label: "钉钉", text: "未接入", tone: "muted" })
})

test("should show wechat online and not guess before feishu/dingtalk info arrives", () => {
  const s = channelSummaries({ wechatRunning: true, feishu: null, dingtalk: null })
  assert.deepEqual(s[0], { key: "ilink", label: "微信", text: "在线", tone: "ok" })
  assert.equal(s[1].text, "读取中")
  assert.equal(s[2].tone, "muted")
})

test("should surface connection errors from feishu/dingtalk in the summary", () => {
  const s = channelSummaries({
    wechatRunning: true,
    feishu: { bound: true, connection: "error", connection_error: "invalid secret" },
    dingtalk: null,
  })
  assert.equal(s[1].tone, "bad")
  assert.match(s[1].text, /invalid secret/)
})
