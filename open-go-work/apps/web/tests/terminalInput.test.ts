import assert from "node:assert/strict"
import { test } from "node:test"
import { inputAction } from "../src/lib/terminalInput.ts"

/** 触屏终端输入模型:半截命令只存在一个地方——要么在输入栏,要么已经在 shell 的行缓冲里。 */

test("enter sends the whole draft as one line and empties the input", () => {
  assert.deepEqual(inputAction("ls -la", { type: "enter" }), { send: ["ls -la\r"], draft: "" })
})

test("enter on an empty draft is a plain newline (re-run prompt, step through pager)", () => {
  assert.deepEqual(inputAction("", { type: "enter" }), { send: ["\r"], draft: "" })
  assert.deepEqual(inputAction("\n", { type: "enter" }), { send: ["\r"], draft: "" })
})

test("an accessory key first hands the half-typed draft to the shell, then sends the key", () => {
  // 打了 "git ch" 点 Tab:shell 收到半截 + Tab,补全出 checkout;输入栏清空,不会重复
  assert.deepEqual(inputAction("git ch", { type: "key", seq: "\t" }), { send: ["git ch", "\t"], draft: "" })
  assert.deepEqual(inputAction("", { type: "key", seq: "\x03" }), { send: ["\x03"], draft: "" })
})

test("multi-line drafts go in as a paste and are not executed line by line", () => {
  const script = "echo one\necho two"
  assert.deepEqual(inputAction(script, { type: "enter" }), {
    send: ["\x1b[200~echo one\necho two\x1b[201~"],
    draft: "",
  })
})

test("switching to direct mode hands the draft over without a newline", () => {
  assert.deepEqual(inputAction("vim ", { type: "direct" }), { send: ["vim "], draft: "" })
  assert.deepEqual(inputAction("", { type: "direct" }), { send: [], draft: "" })
})
