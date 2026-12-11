/** 侧栏数据模型:按机器分组的项目树、会话状态(运行中/待审批/空闲)、搜索与机器筛选、汇总。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  activityCounts,
  activityTotals,
  buildTree,
  firstWaiting,
  sessionState,
  statusSummary,
  type Activity,
  type SessionLite,
} from "../src/lib/sidebarModel.ts"
import type { Machine, MachineRef } from "../src/lib/machines.ts"

const NOW = new Date("2026-12-11T12:00:00Z")
const NONE: Activity = { running: [], waiting: [] }

function ref(id: string, kind: MachineRef["kind"], name: string, online = true): MachineRef {
  return { id, kind, name, online, availability: online ? "available" : "readonly", reason: "" }
}
function project(id: number, name: string, machine: MachineRef | null) {
  return { id, name, machine }
}
function session(id: number, title: string, cc: string | null, minutesAgo = 5): SessionLite {
  return { id, title, cc_session_id: cc, updated_at: new Date(NOW.getTime() - minutesAgo * 60_000).toISOString() }
}
const machines = (list: Array<Partial<Machine> & Pick<Machine, "id" | "kind" | "name">>): Machine[] =>
  list.map((m) => ({
    online: true, state: "running", latest_verdict: "ready", model_source: "gateway", open_workd_version: null,
    os: null, arch: null, last_heartbeat_at: null, project_count: 0, availability: "available", reason: "", ...m,
  })) as Machine[]

test("should rank a session waiting for approval above running above idle", () => {
  const act: Activity = { running: ["a", "b"], waiting: ["b"] }
  assert.equal(sessionState("a", act), "running")
  assert.equal(sessionState("b", act), "waiting")
  assert.equal(sessionState("c", act), "idle")
  assert.equal(sessionState(null, act), "idle")
})

test("should group projects under their machine with server first then local then remote by name", () => {
  const tree = buildTree({
    projects: [
      project(1, "shop", ref("3", "remote", "zz-node")),
      project(2, "core", null),
      project(3, "lab", ref("2", "local", "my-pc")),
      project(4, "api", ref("4", "remote", "aa-node")),
    ],
    sessions: {},
    activity: NONE,
    machines: [],
    query: "",
    machineFilter: "all",
    now: NOW,
  })
  assert.deepEqual(tree.map((m) => m.name), ["服务器", "my-pc", "aa-node", "zz-node"])
  assert.equal(tree[0]?.id, "server")
})

test("should count running and waiting sessions per project and machine", () => {
  const tree = buildTree({
    projects: [project(1, "p", null)],
    sessions: { 1: [session(10, "x", "a"), session(11, "y", "b"), session(12, "z", "c")] },
    activity: { running: ["a", "b"], waiting: ["b"] },
    machines: [],
    query: "",
    machineFilter: "all",
    now: NOW,
  })
  const proj = tree[0]?.projects[0]
  assert.deepEqual([proj?.running, proj?.waiting], [1, 1])
  assert.deepEqual([tree[0]?.running, tree[0]?.waiting], [1, 1])
  assert.deepEqual(proj?.sessions.map((s) => s.state), ["running", "waiting", "idle"])
})

test("should show running and approval wording on rows and relative time on idle rows", () => {
  const tree = buildTree({
    projects: [project(1, "p", null)],
    sessions: { 1: [session(10, "x", "a"), session(11, "y", "b"), session(12, "z", "c", 3)] },
    activity: { running: ["a"], waiting: ["b"] },
    machines: [],
    query: "",
    machineFilter: "all",
    now: NOW,
  })
  assert.deepEqual(tree[0]?.projects[0]?.sessions.map((s) => s.hint), ["运行中", "待审批", "3 分钟前"])
})

test("should filter by machine and by query across session title, project and machine name", () => {
  const base = {
    projects: [project(1, "shop-api", ref("3", "remote", "bj-node")), project(2, "core", null)],
    sessions: { 1: [session(10, "订单导出排查", "a"), session(11, "发版", "b")], 2: [session(12, "迁移评审", "c")] },
    activity: NONE,
    machines: [],
    now: NOW,
  }
  const names = (q: string, f: string) =>
    buildTree({ ...base, query: q, machineFilter: f }).flatMap((m) => m.projects.flatMap((p) => p.sessions.map((s) => s.title)))
  assert.deepEqual(names("", "3"), ["订单导出排查", "发版"])
  assert.deepEqual(names("订单", "all"), ["订单导出排查"])
  assert.deepEqual(names("SHOP", "all"), ["订单导出排查", "发版"]) // 命中项目名:保留其全部会话
  assert.deepEqual(names("bj-node", "all"), ["订单导出排查", "发版"]) // 命中机器名
  assert.deepEqual(names("不存在", "all"), [])
})

test("should carry machine online flag and memory percent into the group", () => {
  const tree = buildTree({
    projects: [project(1, "shop", ref("3", "remote", "bj", false))],
    sessions: {},
    activity: NONE,
    machines: machines([{ id: "3", kind: "remote", name: "bj", online: false, memory: { total_bytes: 10, available_bytes: 2, process_rss_bytes: 1, used_percent: 80, level: "ok" } }]),
    query: "",
    machineFilter: "all",
    now: NOW,
  })
  assert.deepEqual([tree[0]?.online, tree[0]?.memoryPercent], [false, 80])
})

test("should total activity across the tree and pick the first waiting session", () => {
  const tree = buildTree({
    projects: [project(1, "p", null), project(2, "q", ref("3", "remote", "bj"))],
    sessions: { 1: [session(10, "x", "a")], 2: [session(11, "等审批", "b")] },
    activity: { running: ["a", "b"], waiting: ["b"] },
    machines: [],
    query: "",
    machineFilter: "all",
    now: NOW,
  })
  assert.deepEqual(activityTotals(tree), { running: 1, waiting: 1, active: 2 })
  const w = firstWaiting(tree)
  assert.deepEqual([w?.title, w?.projectName, w?.projectId], ["等审批", "q", 2])
})

test("should fold bot and lamp health into one summary pill", () => {
  assert.deepEqual(statusSummary({ botRunning: true, lamps: [{ ok: true }] }), { issues: 0, label: "运行正常", tone: "ok" })
  assert.deepEqual(statusSummary({ botRunning: true, lamps: [{ ok: false }, { ok: true }, { ok: false }] }), {
    issues: 2, label: "2 项需关注", tone: "warn",
  })
  assert.deepEqual(statusSummary({ botRunning: false, lamps: [] }), { issues: 1, label: "机器人离线", tone: "bad" })
  assert.deepEqual(statusSummary({ botRunning: null, lamps: [] }), { issues: 0, label: "连接中", tone: "muted" })
})

test("should count waiting sessions once even though they are also busy in the pool", () => {
  assert.deepEqual(activityCounts({ running: ["a", "b", "c"], waiting: ["b"] }), { running: 2, waiting: 1, active: 3 })
  assert.deepEqual(activityCounts({ running: [], waiting: [] }), { running: 0, waiting: 0, active: 0 })
})
