import assert from "node:assert/strict"
import { test } from "node:test"
import { terminalPath, terminalTitle } from "../src/lib/terminalTarget.ts"

test("should route project targets to /ws/terminal and machine targets to /ws/machine-terminal", () => {
  assert.equal(terminalPath({ kind: "project", id: 7 }), "/ws/terminal/7")
  assert.equal(terminalPath({ kind: "machine", id: "3" }), "/ws/machine-terminal/3")
})

test("should title machine terminals by name and fall back to id", () => {
  assert.equal(terminalTitle({ kind: "machine", id: "3" }, "bj-node"), "bj-node 终端")
  assert.equal(terminalTitle({ kind: "machine", id: "3" }), "机器 #3 终端")
  assert.equal(terminalTitle({ kind: "project", id: 7 }), "项目 #7 终端")
})

test("should encode machine ids so a hostile id cannot escape the path", () => {
  assert.equal(terminalPath({ kind: "machine", id: "../x" }), "/ws/machine-terminal/..%2Fx")
})
