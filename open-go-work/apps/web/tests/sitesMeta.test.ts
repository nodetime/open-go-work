/** sitesMeta 纯函数用例:端口解析(段内校验)、站点 URL 拼装、状态灯元数据。
 *  跑法:npm test(node --test,零依赖,不进 vite/tsc 链)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { parseSitePort, siteStatusMeta, siteUrl } from "../src/features/site/meta.ts"

test("端口解析:段内数字直达", () => {
  assert.equal(parseSitePort("4700"), 4700)
  assert.equal(parseSitePort("4799"), 4799)
  assert.equal(parseSitePort(" 4705 "), 4705) // 首尾空白容忍
})

test("端口解析:段外一律拒(8080 这类是命令参数不是端口)", () => {
  assert.equal(parseSitePort("8080"), null)
  assert.equal(parseSitePort("4699"), null)
  assert.equal(parseSitePort("4800"), null)
})

test("端口解析:非数字与空串拒", () => {
  assert.equal(parseSitePort("abc"), null)
  assert.equal(parseSitePort(""), null)
  assert.equal(parseSitePort("47 01"), null)
})

test("站点 URL:hostname + 段内端口", () => {
  assert.equal(siteUrl(4701, "192.168.1.5"), "http://192.168.1.5:4701")
})

test("站点 URL:无端口(未分配)给 null", () => {
  assert.equal(siteUrl(null, "192.168.1.5"), null)
  assert.equal(siteUrl(0, "192.168.1.5"), null)
})

test("站点 URL:hostname 空(如 file:// 场景)回环兜底", () => {
  assert.equal(siteUrl(4701, ""), "http://127.0.0.1:4701")
})

test("状态灯:已知状态给中文标签与灯色", () => {
  assert.equal(siteStatusMeta("running").label, "运行中")
  assert.equal(siteStatusMeta("paused").label, "已暂停")
  assert.equal(siteStatusMeta("dead").label, "已挂")
})

test("状态灯:未知状态原样透显且灯灰(后端新增态不炸 UI)", () => {
  const m = siteStatusMeta("quantum")
  assert.equal(m.label, "quantum")
  assert.match(m.dot, /bg-border/)
})
