import assert from "node:assert/strict"
import { test } from "node:test"
import {
  terminalOrigin,
  terminalPath,
  terminalTargetFromPath,
  terminalTitle,
  terminalUrl,
} from "../src/lib/terminalTarget.ts"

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

test("should build standalone terminal page urls and parse them back", () => {
  const machine = { kind: "machine", id: "1" } as const
  const project = { kind: "project", id: 7 } as const
  assert.equal(terminalUrl(machine), "/terminal/machine/1")
  assert.equal(terminalUrl(project), "/terminal/project/7")
  assert.deepEqual(terminalTargetFromPath("/terminal/machine/1"), machine)
  assert.deepEqual(terminalTargetFromPath("/terminal/project/7"), project)
  assert.deepEqual(terminalTargetFromPath("/terminal/machine/a%2Fb"), { kind: "machine", id: "a/b" })
})

test("should only treat exact terminal paths as terminal pages", () => {
  for (const p of ["/", "/machines", "/terminal", "/terminal/machine", "/terminal/machine/", "/terminal/machine/1/x", "/terminal/nope/1", "/terminal/project/abc", "/terminal/machine/%E0%A4%A"]) {
    assert.equal(terminalTargetFromPath(p), null, p)
  }
})

test("should send a closed terminal tab back to where it came from", () => {
  assert.equal(terminalOrigin({ kind: "machine", id: "1" }), "/machines")
  assert.equal(terminalOrigin({ kind: "project", id: 7 }), "/projects")
})
