/** clipboardFiles 用例:截图命名/原名透传/超限拒绝/多文件/纯文本空手。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { clipboardFiles } from "../src/lib/clipboard.ts"

const NOW = new Date(2026, 9, 14, 8, 30, 15) // 2026-10-14 08:30:15

test("无名截图自动带时间戳命名", () => {
  const shot = new File([new Uint8Array([1])], "image.png", { type: "image/png" })
  const { files, rejects } = clipboardFiles({ files: [shot] }, NOW)
  assert.equal(rejects.length, 0)
  assert.equal(files[0].name, "截图_1014_083015.png")
  assert.equal(files[0].type, "image/png")
})

test("jpeg 截图扩展名归一为 jpg", () => {
  const shot = new File([new Uint8Array([1])], "image.jpeg", { type: "image/jpeg" })
  const { files } = clipboardFiles({ files: [shot] }, NOW)
  assert.ok(files[0].name.endsWith(".jpg"))
})

test("复制的文件保留原名(不算截图)", () => {
  const named = new File([new Uint8Array([1])], "门头照.png", { type: "image/png" })
  const pdf = new File([new Uint8Array([1])], "报告.pdf", { type: "application/pdf" })
  const { files } = clipboardFiles({ files: [named, pdf] }, NOW)
  assert.deepEqual(files.map((f) => f.name), ["门头照.png", "报告.pdf"])
})

test("超 20MB 拒绝并给出原因", () => {
  const big = new File([new Uint8Array(21 * 1024 * 1024)], "大文件.zip", { type: "application/zip" })
  const ok = new File([new Uint8Array([1])], "小.txt", { type: "text/plain" })
  const { files, rejects } = clipboardFiles({ files: [big, ok] }, NOW)
  assert.deepEqual(files.map((f) => f.name), ["小.txt"]) // 其余照收
  assert.equal(rejects.length, 1)
  assert.ok(rejects[0].includes("大文件.zip"))
})

test("纯文本粘贴:空手返回,调用方不拦截", () => {
  assert.deepEqual(clipboardFiles({ files: [] }), { files: [], rejects: [] })
  assert.deepEqual(clipboardFiles(null), { files: [], rejects: [] })
})
