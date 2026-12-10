/** 一键接入的纯函数:进度映射、错误呈现、回连地址提示、表单校验与请求体拼装。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import {
  ENROLL_PROGRESS,
  DEFAULT_WORK_DIR,
  buildEnrollJobBody,
  ENROLL_FIELD_ORDER,
  describeJobError,
  enrollFieldErrors,
  isLoopbackServerUrl,
  nodeIdFromMessage,
  progressStatuses,
  validateEnrollForm,
  type EnrollForm,
  type EnrollJobView,
} from "../src/lib/enrollJob.ts"

function view(over: Partial<EnrollJobView>): EnrollJobView {
  return { state: "running", step: null, log: [], error: null, assessment: null, node_id: null, ...over }
}

function form(over: Partial<EnrollForm> = {}): EnrollForm {
  return {
    name: "ali-prod", label: "remote", host: "203.0.113.9", port: "22", user: "root",
    authMethod: "password", password: "pw", privateKey: "", keyPath: "", passphrase: "",
    workDir: "", serverUrl: "https://ogw.example.com", ...over,
  }
}

const KEYS = ENROLL_PROGRESS.map((row) => row.key)
const indexOf = (key: string): number => KEYS.indexOf(key)

// --- 进度 ---

test("should_mark_steps_before_current_as_done_and_current_as_active", () => {
  const statuses = progressStatuses(view({ state: "running", step: "node" }))
  assert.deepEqual(statuses.slice(0, indexOf("node")), Array(indexOf("node")).fill("done"))
  assert.equal(statuses[indexOf("node")], "active")
  assert.ok(statuses.slice(indexOf("node") + 1).every((s) => s === "pending"))
})

test("should_start_with_first_row_active_when_step_not_reported_yet", () => {
  const statuses = progressStatuses(view({ state: "connecting", step: null }))
  assert.equal(statuses[0], "active")
  assert.ok(statuses.slice(1).every((s) => s === "pending"))
})

test("should_mark_current_step_failed_when_job_failed", () => {
  const statuses = progressStatuses(view({ state: "failed", step: "doctor" }))
  assert.equal(statuses[indexOf("doctor")], "failed")
  assert.ok(statuses.slice(0, indexOf("doctor")).every((s) => s === "done"))
  assert.ok(statuses.slice(indexOf("doctor") + 1).every((s) => s === "pending"))
})

test("should_mark_everything_done_when_job_done", () => {
  assert.ok(progressStatuses(view({ state: "done", step: "done" })).every((s) => s === "done"))
})

test("should_map_supervise_and_waiting_online_to_same_progress_row", () => {
  const a = progressStatuses(view({ state: "running", step: "supervise" }))
  const b = progressStatuses(view({ state: "waiting_online", step: "waiting_online" }))
  assert.deepEqual(a, b)
  assert.equal(a[indexOf("online")], "active")
})

test("should_leave_active_row_pending_when_job_cancelled", () => {
  const statuses = progressStatuses(view({ state: "cancelled", step: "bundle" }))
  assert.equal(statuses[indexOf("bundle")], "pending")
  assert.ok(statuses.slice(0, indexOf("bundle")).every((s) => s === "done"))
})

// --- 错误呈现 ---

test("should_return_trust_host_key_action_when_code_is_host_key_changed", () => {
  assert.equal(describeJobError({ code: "host_key_changed", message: "x" }).action, "trust_host_key")
})

test("should_return_retry_action_when_code_is_env_blocked_or_enroll_failed", () => {
  for (const code of ["env_blocked", "enroll_failed", "ssh_unreachable", "ssh_auth_failed", "install_failed"]) {
    assert.equal(describeJobError({ code, message: "x" }).action, "retry", code)
  }
})

test("should_return_view_machine_action_when_code_is_already_enrolled", () => {
  assert.equal(describeJobError({ code: "already_enrolled", message: "x" }).action, "view_machine")
})

test("should_return_none_action_and_manual_hint_when_bundle_missing", () => {
  const described = describeJobError({ code: "bundle_missing", message: "x" })
  assert.equal(described.action, "none")
  assert.match(described.hint, /手动接入/)
})

test("should_fall_back_to_generic_retry_when_code_unknown", () => {
  const described = describeJobError({ code: "something_new", message: "boom" })
  assert.equal(described.action, "retry")
  assert.match(described.hint, /boom/)
})

// --- 回连地址 ---

test("should_treat_localhost_127_0_0_1_ipv6_loopback_and_0_0_0_0_as_loopback", () => {
  for (const url of ["http://localhost:8300", "http://127.0.0.1:8300", "http://127.1.2.3", "http://[::1]:8300", "http://0.0.0.0:8300", "https://app.localhost"]) {
    assert.equal(isLoopbackServerUrl(url), true, url)
  }
})

test("should_not_flag_public_host_as_loopback", () => {
  for (const url of ["https://ogw.example.com", "http://203.0.113.9:8300", "http://192.168.1.5:8300", "not a url"]) {
    assert.equal(isLoopbackServerUrl(url), false, url)
  }
})

// --- 表单 ---

test("should_accept_valid_password_form", () => {
  assert.equal(validateEnrollForm(form()), null)
})

test("should_reject_form_when_name_invalid_or_host_empty_or_port_out_of_range", () => {
  assert.match(validateEnrollForm(form({ name: "bad name" })) ?? "", /名称/)
  assert.match(validateEnrollForm(form({ name: "" })) ?? "", /名称/)
  assert.match(validateEnrollForm(form({ host: "  " })) ?? "", /主机/)
  assert.match(validateEnrollForm(form({ port: "0" })) ?? "", /端口/)
  assert.match(validateEnrollForm(form({ port: "70000" })) ?? "", /端口/)
  assert.match(validateEnrollForm(form({ port: "2x" })) ?? "", /端口/)
  assert.match(validateEnrollForm(form({ user: "" })) ?? "", /用户名/)
})

test("should_require_password_when_method_is_password_and_key_when_method_is_key", () => {
  assert.match(validateEnrollForm(form({ password: "" })) ?? "", /密码/)
  assert.match(validateEnrollForm(form({ authMethod: "key", privateKey: "", keyPath: "" })) ?? "", /私钥/)
  assert.equal(validateEnrollForm(form({ authMethod: "key", keyPath: "/home/me/.ssh/id_ed25519" })), null)
  assert.equal(validateEnrollForm(form({ authMethod: "key", privateKey: "-----BEGIN OPENSSH PRIVATE KEY-----" })), null)
})

test("should_allow_blank_port_and_default_it_to_22", () => {
  assert.equal(validateEnrollForm(form({ port: "" })), null)
  assert.equal(buildEnrollJobBody(form({ port: "" }), false).ssh.port, 22)
})

test("should_reject_non_http_server_url", () => {
  assert.match(validateEnrollForm(form({ serverUrl: "ftp://x" })) ?? "", /回连地址/)
  assert.match(validateEnrollForm(form({ serverUrl: "" })) ?? "", /回连地址/)
})

test("should_default_work_dir_to_tilde_workspace_when_blank", () => {
  assert.equal(buildEnrollJobBody(form({ workDir: "  " }), false).work_dir, DEFAULT_WORK_DIR)
  assert.equal(DEFAULT_WORK_DIR, "~/workspace")
  assert.equal(buildEnrollJobBody(form({ workDir: "/srv/work" }), false).work_dir, "/srv/work")
})

// --- 请求体 ---

test("should_build_body_with_password_auth", () => {
  const body = buildEnrollJobBody(form({ name: " ali-prod ", host: " 203.0.113.9 " }), false)
  assert.deepEqual(body, {
    name: "ali-prod", label: "remote", work_dir: "~/workspace", server_url: "https://ogw.example.com",
    replace_host_key: false, reinstall: false,
    ssh: { host: "203.0.113.9", port: 22, user: "root", auth: { method: "password", password: "pw" } },
  })
})

test("should_keep_password_exactly_as_typed_without_trimming", () => {
  const body = buildEnrollJobBody(form({ password: " pw with spaces " }), false)
  assert.deepEqual(body.ssh.auth, { method: "password", password: " pw with spaces " })
})

test("should_build_body_with_inline_key_and_passphrase", () => {
  const body = buildEnrollJobBody(form({ authMethod: "key", privateKey: "PEM", passphrase: "pp", password: "ignored" }), false)
  assert.deepEqual(body.ssh.auth, { method: "key", private_key: "PEM", passphrase: "pp" })
})

test("should_build_body_with_key_path_only", () => {
  const body = buildEnrollJobBody(form({ authMethod: "key", keyPath: "/k/id", privateKey: "  " }), false)
  assert.deepEqual(body.ssh.auth, { method: "key", key_path: "/k/id" })
})

test("should_set_replace_host_key_only_when_requested", () => {
  assert.equal(buildEnrollJobBody(form(), false).replace_host_key, false)
  assert.equal(buildEnrollJobBody(form(), true).replace_host_key, true)
})

test("should_extract_node_id_from_already_enrolled_message", () => {
  assert.equal(nodeIdFromMessage("already enrolled name=old node_id=3(退出码 3)"), 3)
  assert.equal(nodeIdFromMessage("no id here"), null)
})

test("should_offer_reinstall_for_errors_a_reinstall_can_fix", () => {
  for (const code of ["already_enrolled", "online_timeout", "install_failed"]) {
    assert.equal(describeJobError({ code, message: "x" }).reinstallable, true, code)
  }
  for (const code of ["ssh_auth_failed", "ssh_unreachable", "env_blocked", "bundle_missing", "name_taken", "unsupported_platform"]) {
    assert.equal(describeJobError({ code, message: "x" }).reinstallable, false, code)
  }
})

test("should_set_reinstall_only_when_requested", () => {
  assert.equal(buildEnrollJobBody(form(), false).reinstall, false)
  assert.equal(buildEnrollJobBody(form(), false, true).reinstall, true)
})

test("should_keep_replace_host_key_independent_of_reinstall", () => {
  const body = buildEnrollJobBody(form(), true, true)
  assert.equal(body.replace_host_key, true)
  assert.equal(body.reinstall, true)
})

// --- 逐字段校验(内联错误用;与 validateEnrollForm 同源) ---

test("should_return_no_field_errors_when_form_valid", () => {
  assert.deepEqual(enrollFieldErrors(form()), {})
})

test("should_report_every_invalid_field_at_once", () => {
  const errors = enrollFieldErrors(form({ name: "", host: " ", port: "0", user: "", password: "", serverUrl: "x" }))
  assert.deepEqual(Object.keys(errors).sort(), ["host", "name", "password", "port", "serverUrl", "user"])
})

test("should_attach_key_error_to_private_key_field_when_method_is_key", () => {
  const errors = enrollFieldErrors(form({ authMethod: "key", privateKey: "", keyPath: "" }))
  assert.deepEqual(Object.keys(errors), ["privateKey"])
})

test("should_keep_validate_enroll_form_equal_to_first_field_error_in_order", () => {
  const samples = [
    form({ name: "", port: "x" }),
    form({ host: "", password: "" }),
    form({ user: "", serverUrl: "" }),
    form({ authMethod: "key", privateKey: "", keyPath: "", serverUrl: "ftp://x" }),
    form(),
  ]
  for (const sample of samples) {
    const errors = enrollFieldErrors(sample)
    const first = ENROLL_FIELD_ORDER.find((field) => errors[field] !== undefined)
    assert.equal(validateEnrollForm(sample), first === undefined ? null : errors[first])
  }
})
