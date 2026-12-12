/** 机器页纯函数用例:分组排序、徽标、评估分级、启动命令、项目归属锁、错误解析。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  buildEnrollCommand,
  formatRelative,
  gradeItem,
  groupMachines,
  isValidMachineName,
  machineSubline,
  memoryAlertBadge,
  modelOptions,
  memorySummary,
  parseApiError,
  projectBadge,
  projectLock,
  sendButtonDisabled,
  sortAssessmentItems,
  stateBadge,
  verdictBadge,
  type AssessmentItem,
  type Machine,
  type MachineRef,
} from "../src/lib/machines.ts"

function machine(over: Partial<Machine>): Machine {
  return {
    id: "1", kind: "local", name: "m", online: true, state: "running", latest_verdict: "ready",
    model_source: "gateway", open_workd_version: "0.1.0", os: "linux", arch: "x64",
    last_heartbeat_at: null, project_count: 0, availability: "available", reason: "", ...over,
  }
}

function ref(over: Partial<MachineRef>): MachineRef {
  return { id: "1", kind: "remote", name: "box", online: true, availability: "available", reason: "", ...over }
}

test("should_put_server_first_then_local_then_remote_when_grouping", () => {
  const g = groupMachines([
    machine({ id: "3", kind: "remote", name: "r1" }),
    machine({ id: "server", kind: "server", name: "控制面" }),
    machine({ id: "2", kind: "local", name: "b" }),
    machine({ id: "1", kind: "local", name: "a" }),
  ])
  assert.equal(g.server?.id, "server")
  assert.deepEqual(g.local.map((m) => m.name), ["a", "b"])
  assert.deepEqual(g.remote.map((m) => m.name), ["r1"])
})

test("should_return_null_server_when_list_has_no_server_entry", () => {
  assert.equal(groupMachines([machine({})]).server, null)
})

test("should_label_stale_node_as_lost_when_state_is_stale", () => {
  const badge = stateBadge(machine({ state: "stale", online: false }))
  assert.deepEqual(badge, { label: "失联", tone: "bad" })
})

test("should_label_revoked_when_availability_is_unassigned", () => {
  assert.equal(stateBadge(machine({ availability: "unassigned", state: "stale" })).label, "已吊销")
})

test("should_label_server_online_when_kind_is_server", () => {
  assert.deepEqual(stateBadge(machine({ kind: "server", state: null })), { label: "在线", tone: "ok" })
})

test("should_fall_back_to_online_flag_when_state_unknown", () => {
  assert.equal(stateBadge(machine({ state: "weird", online: false })).label, "离线")
})

test("should_map_verdicts_when_building_badge", () => {
  assert.equal(verdictBadge("ready").tone, "ok")
  assert.equal(verdictBadge("conditional").tone, "warn")
  assert.equal(verdictBadge("blocked").tone, "bad")
  assert.equal(verdictBadge(null).label, "未评估")
})

test("should_grade_soft_failure_as_warn_when_item_not_ok", () => {
  assert.equal(gradeItem({ ok: false, level: "soft" }), "WARN")
  assert.equal(gradeItem({ ok: false, level: "hard" }), "FAIL")
  assert.equal(gradeItem({ ok: true, level: "hard" }), "PASS")
})

test("should_sort_fail_before_warn_before_pass_when_listing_items", () => {
  const items: AssessmentItem[] = [
    { id: "a", ok: true, level: "hard", detail: "" },
    { id: "b", ok: false, level: "soft", detail: "" },
    { id: "c", ok: false, level: "hard", detail: "" },
    { id: "d", ok: true, level: "soft", detail: "" },
  ]
  assert.deepEqual(sortAssessmentItems(items).map((i) => i.id), ["c", "b", "a", "d"])
})

test("should_format_seconds_precision_when_recent", () => {
  const now = new Date("2026-12-10T10:00:30Z")
  assert.equal(formatRelative("2026-12-10T10:00:18Z", now), "12 秒前")
  assert.equal(formatRelative("2026-12-10T09:57:00Z", now), "3 分钟前")
  assert.equal(formatRelative("2026-12-10T07:00:00Z", now), "3 小时前")
  assert.equal(formatRelative("2026-12-05T10:00:00Z", now), "5 天前")
})

test("should_say_never_when_heartbeat_missing_or_invalid", () => {
  assert.equal(formatRelative(null), "从未")
  assert.equal(formatRelative("garbage"), "从未")
})

test("should_build_enroll_command_with_equals_token_form_when_all_fields_given", () => {
  const cmd = buildEnrollCommand({
    serverOrigin: "https://ogw.example.com", token: "owt_abc", name: "mac-1", label: "local",
  })
  assert.equal(cmd, "open-workd enroll --server https://ogw.example.com --token=owt_abc --name mac-1 --label local")
})

test("should_validate_machine_name_like_backend_pattern", () => {
  assert.equal(isValidMachineName("mac-1.local_x"), true)
  assert.equal(isValidMachineName("带空格 名"), false)
  assert.equal(isValidMachineName(""), false)
})

test("should_not_lock_when_machine_missing_or_server", () => {
  assert.equal(projectLock(undefined).locked, false)
  assert.equal(projectLock(ref({ kind: "server", id: "server" })).locked, false)
  assert.equal(projectLock(ref({ kind: "server", id: "server" })).remote, false)
})

test("should_lock_with_reason_when_machine_readonly", () => {
  const lock = projectLock(ref({ availability: "readonly", online: false, reason: "机器离线,项目只读" }))
  assert.deepEqual(lock, { locked: true, remote: true, reason: "机器离线,项目只读", notice: "" })
})

test("should_lock_with_fallback_reason_when_unassigned_without_reason", () => {
  const lock = projectLock(ref({ availability: "unassigned", reason: "" }))
  assert.equal(lock.locked, true)
  assert.equal(lock.reason, "项目未分配可用机器")
})

test("should_keep_unlocked_but_carry_notice_when_available_degraded", () => {
  const lock = projectLock(ref({ reason: "机器状态降级,项目可用但请留意" }))
  assert.equal(lock.locked, false)
  assert.equal(lock.remote, true)
  assert.equal(lock.notice, "机器状态降级,项目可用但请留意")
})

test("should_show_server_badge_when_project_has_no_machine", () => {
  assert.deepEqual(projectBadge(null), { label: "服务器", online: true, tone: "muted" })
})

test("should_show_machine_name_with_bad_tone_when_readonly", () => {
  const b = projectBadge(ref({ name: "box", availability: "readonly", online: false }))
  assert.deepEqual(b, { label: "box", online: false, tone: "bad" })
})

test("should_parse_code_and_message_when_detail_is_object", () => {
  const e = parseApiError({ detail: { code: "machine_unavailable", message: "机器 box 离线" } }, 409)
  assert.deepEqual(e, { code: "machine_unavailable", message: "机器 box 离线" })
})

test("should_parse_plain_string_detail_without_code", () => {
  assert.deepEqual(parseApiError({ detail: "同名项目已存在" }, 409), { code: null, message: "同名项目已存在" })
})

test("should_fall_back_to_status_when_body_unparseable", () => {
  assert.deepEqual(parseApiError(null, 502), { code: null, message: "HTTP 502" })
})

test("should_keep_stop_enabled_when_locked_but_task_running", () => {
  assert.equal(sendButtonDisabled({ locked: true }, true), false)
})

test("should_disable_send_when_locked_and_idle", () => {
  assert.equal(sendButtonDisabled({ locked: true }, false), true)
})

test("should_enable_send_when_not_locked", () => {
  assert.equal(sendButtonDisabled({ locked: false }, false), false)
})

test("should_append_ssh_address_to_subline_when_machine_has_ssh_target", () => {
  const withSsh = machine({ os: "linux", arch: "x64", open_workd_version: "0.1.0", ssh_target: { host: "203.0.113.9", port: 22, user: "root", auth: "password", key_path: null } })
  assert.equal(machineSubline(withSsh), "linux/x64 · v0.1.0 · root@203.0.113.9:22")
})

test("should_show_each_machine_own_claude_code_version_in_subline", () => {
  const node = machine({ os: "linux", arch: "x64", open_workd_version: "0.1.0", claude_version: "2.1.341" })
  assert.equal(machineSubline(node), "linux/x64 · v0.1.0 · CC 2.1.341")
  // 服务器行没有系统/节点程序版本:副标题就是它自己的 CC 版本
  const server = machine({ os: null, arch: null, open_workd_version: null, claude_version: "2.1.346", ssh_target: null })
  assert.equal(machineSubline(server), "CC 2.1.346")
})

test("should_keep_subline_unchanged_when_machine_has_no_ssh_target", () => {
  assert.equal(machineSubline(machine({ os: "linux", arch: "x64", open_workd_version: "0.1.0" })), "linux/x64 · v0.1.0")
  assert.equal(machineSubline(machine({ os: null, arch: null, open_workd_version: null, ssh_target: null })), "")
})

// ------------------------------------------------------------------ 内存展示
const GIB = 1024 ** 3

test("should format used/total with percent and carry server level when memory reported", () => {
  const m = machine({
    memory: { total_bytes: 10 * GIB, available_bytes: 2.8 * GIB, process_rss_bytes: 100 * 1024 ** 2, used_percent: 72, level: "ok" },
  })
  assert.deepEqual(memorySummary(m), { text: "7.2 / 10.0 GiB (72%)", level: "ok", rss: "进程 100 MiB" })
})

test("should keep warn and critical levels from the server without recomputing", () => {
  const warn = machine({ memory: { total_bytes: GIB, available_bytes: 0, process_rss_bytes: 0, used_percent: 90, level: "warn" } })
  assert.equal(memorySummary(warn)?.level, "warn")
})

test("should say not reported for an online node without memory and null for offline or server", () => {
  assert.deepEqual(memorySummary(machine({ online: true, memory: null })), { text: "未上报", level: "unknown", rss: "" })
  assert.equal(memorySummary(machine({ online: false, memory: null })), null)
  assert.equal(memorySummary(machine({ kind: "server", memory: null })), null)
})

test("should only raise a list badge when memory is warn or critical", () => {
  const mem = (level: "ok" | "warn" | "critical", pct: number) =>
    machine({ memory: { total_bytes: GIB, available_bytes: 0, process_rss_bytes: 0, used_percent: pct, level } })
  assert.equal(memoryAlertBadge(mem("ok", 40)), null)
  assert.deepEqual(memoryAlertBadge(mem("warn", 88)), { label: "内存 88%", tone: "warn" })
  assert.deepEqual(memoryAlertBadge(mem("critical", 97)), { label: "内存 97%", tone: "bad" })
  assert.equal(memoryAlertBadge(machine({ online: false, memory: null })), null)
})

// ------------------------------------------------------------------ 会话模型选项空间
test("should offer CC aliases for subscription machines and gateway aliases otherwise", () => {
  const gateway = ["glm-5", "kimi"]
  const ref = (source: "gateway" | "subscription" | null): MachineRef => ({
    id: "3", kind: "remote", name: "bj", online: true, availability: "available", reason: "", model_source: source,
  })
  assert.deepEqual(modelOptions(ref("subscription"), gateway), {
    aliases: ["opus", "sonnet", "haiku"], defaultHint: "跟随机器订阅账号",
  })
  assert.deepEqual(modelOptions(ref("gateway"), gateway), { aliases: gateway, defaultHint: "跟随项目" })
  assert.deepEqual(modelOptions(null, gateway), { aliases: gateway, defaultHint: "跟随项目" })
})
