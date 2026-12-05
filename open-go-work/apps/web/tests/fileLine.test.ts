/** fileLine.ts 用例:file:line 链接化纯函数(§5.1)——普通路径:行号命中、
 *  fenced code 跳过(含流式未闭合围栏)、扩展名边界(1-4 字母)、无扩展名
 *  不命中、URL 冒号数字不误伤、全局正则无状态泄漏(流式每帧重跑口径)。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { linkifyFileLine } from "../src/lib/fileLine.ts"

test("普通路径:行号命中 → [path:line](#ogw-open:path:line)", () => {
  assert.equal(
    linkifyFileLine("改了 routes.py:860 那段鉴权"),
    "改了 [routes.py:860](#ogw-open:routes.py:860) 那段鉴权",
  )
  // 嵌套目录路径整段命中 + 同行多命中
  assert.equal(
    linkifyFileLine("src/api/routes.py:860 与 web/src/lib/quote.ts:30 都要动"),
    "[src/api/routes.py:860](#ogw-open:src/api/routes.py:860) 与 " +
      "[web/src/lib/quote.ts:30](#ogw-open:web/src/lib/quote.ts:30) 都要动",
  )
  // 中文紧贴路径也命中(中文字符不在路径字符集,匹配起点自然落在路径首字符)
  assert.equal(linkifyFileLine("见notes.md:7"), "见[notes.md:7](#ogw-open:notes.md:7)")
})

test("fenced code 块内不替换(路径是数据不是导航),围栏外照常替换", () => {
  const md = [
    "先看 main.py:1 的入口",
    "```python",
    'print(open("config.yaml:3"))  # config.yaml:3 是字符串不是跳转',
    "```",
    "再看 notes.md:7 收尾",
  ].join("\n")
  assert.equal(
    linkifyFileLine(md),
    [
      "先看 [main.py:1](#ogw-open:main.py:1) 的入口",
      "```python",
      'print(open("config.yaml:3"))  # config.yaml:3 是字符串不是跳转',
      "```",
      "再看 [notes.md:7](#ogw-open:notes.md:7) 收尾",
    ].join("\n"),
  )
})

test("未闭合 fenced(流式帧里代码块刚开头):围栏之后的内容按代码处理", () => {
  const streaming = "前话 routes.py:860\n```ts\nconst x = load('a.ts:9')"
  assert.equal(
    linkifyFileLine(streaming),
    "前话 [routes.py:860](#ogw-open:routes.py:860)\n```ts\nconst x = load('a.ts:9')",
  )
})

test("扩展名边界:1-4 字母命中,超 4 字母不命中", () => {
  assert.equal(linkifyFileLine("a.flac:9 够 4 字母"), "[a.flac:9](#ogw-open:a.flac:9) 够 4 字母")
  assert.equal(linkifyFileLine("schema.classic:12 超 4 字母"), "schema.classic:12 超 4 字母")
  assert.equal(linkifyFileLine("config.yamlx:1 也不命中"), "config.yamlx:1 也不命中")
})

test("无扩展名不命中:裸标识符:数字、目录路径:数字都原样", () => {
  assert.equal(linkifyFileLine("routes:860 只是词"), "routes:860 只是词")
  assert.equal(linkifyFileLine("/api/v1/items:3 无扩展名"), "/api/v1/items:3 无扩展名")
})

test("URL 里的冒号数字不误伤", () => {
  const urls = "预览 http://127.0.0.1:5199 与 http://localhost:5199 都不动"
  assert.equal(linkifyFileLine(urls), urls)
})

test("无命中/空串原样返回(普通消息零开销)", () => {
  assert.equal(linkifyFileLine(""), "")
  assert.equal(linkifyFileLine("就是一句话,没有坐标"), "就是一句话,没有坐标")
})

test("全局正则无状态泄漏:连续调用互不干扰(流式每帧重跑口径)", () => {
  linkifyFileLine("先跑一次 a.py:1")
  assert.equal(linkifyFileLine("再跑 b.ts:22"), "再跑 [b.ts:22](#ogw-open:b.ts:22)")
  assert.equal(linkifyFileLine("最后 c.go:3"), "最后 [c.go:3](#ogw-open:c.go:3)")
})
