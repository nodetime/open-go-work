/** 一键接入的展示层纯函数:耗时、步骤说明、进度播报、日志吸底、SSH 地址、私钥识别、结果标题与动作。 */
import assert from "node:assert/strict"
import { test } from "node:test"
import { ENROLL_PROGRESS, describeJobError, type EnrollJobView, type ProgressStatus } from "../src/lib/enrollJob.ts"
import {
  STEP_HINTS,
  formatElapsed,
  isNearBottom,
  privateKeyHint,
  progressAnnouncement,
  resultActions,
  resultHeadline,
  sshAddress,
  summarizeProgress,
} from "../src/lib/enrollView.ts"

function view(over: Partial<EnrollJobView>): EnrollJobView {
  return { state: "running", step: null, log: [], error: null, assessment: null, node_id: null, ...over }
}

const failed = (code: string, message = ""): EnrollJobView => view({ state: "failed", error: { code, message } })

// --- 耗时 ---

test("should_format_elapsed_as_minutes_and_padded_seconds_when_under_an_hour", () => {
  assert.equal(formatElapsed(0), "0:00")
  assert.equal(formatElapsed(7_900), "0:07")
  assert.equal(formatElapsed(65_000), "1:05")
})

test("should_format_elapsed_with_hours_when_over_an_hour", () => {
  assert.equal(formatElapsed(3_723_000), "1:02:03")
})

test("should_clamp_negative_or_invalid_elapsed_to_zero", () => {
  assert.equal(formatElapsed(-500), "0:00")
  assert.equal(formatElapsed(Number.NaN), "0:00")
})

// --- 步骤说明 ---

test("should_have_a_hint_for_every_progress_row", () => {
  for (const row of ENROLL_PROGRESS) assert.ok(STEP_HINTS[row.key], `missing hint for ${row.key}`)
})

// --- 进度摘要与播报 ---

test("should_summarize_current_index_and_done_count_when_running", () => {
  const statuses: ProgressStatus[] = ["done", "done", "active", "pending", "pending", "pending", "pending", "pending"]
  assert.deepEqual(summarizeProgress(statuses), { total: 8, done: 2, current: 2 })
})

test("should_point_current_at_failed_row_when_job_failed", () => {
  const statuses: ProgressStatus[] = ["done", "failed", "pending"]
  assert.equal(summarizeProgress(statuses).current, 1)
})

test("should_report_no_current_row_when_all_done_or_all_pending", () => {
  assert.equal(summarizeProgress(["done", "done"]).current, -1)
  assert.equal(summarizeProgress(["pending", "pending"]).current, -1)
})

test("should_announce_step_position_and_label_when_a_row_is_active", () => {
  const statuses: ProgressStatus[] = ENROLL_PROGRESS.map((_, index) => (index < 2 ? "done" : index === 2 ? "active" : "pending"))
  assert.equal(progressAnnouncement(statuses), `第 3 步,共 8 步:${ENROLL_PROGRESS[2].label}`)
})

test("should_announce_nothing_when_no_row_is_active", () => {
  assert.equal(progressAnnouncement(ENROLL_PROGRESS.map(() => "done")), "")
})

// --- 日志吸底 ---

test("should_treat_log_as_near_bottom_when_within_threshold", () => {
  assert.equal(isNearBottom({ scrollTop: 180, scrollHeight: 400, clientHeight: 200 }), true)
})

test("should_not_treat_log_as_near_bottom_when_user_scrolled_up", () => {
  assert.equal(isNearBottom({ scrollTop: 40, scrollHeight: 400, clientHeight: 200 }), false)
})

test("should_treat_short_log_without_overflow_as_near_bottom", () => {
  assert.equal(isNearBottom({ scrollTop: 0, scrollHeight: 120, clientHeight: 200 }), true)
})

// --- SSH 地址 ---

test("should_format_ssh_address_like_machine_subline", () => {
  assert.equal(sshAddress({ user: " root ", host: " 203.0.113.9 ", port: "2222" }), "root@203.0.113.9:2222")
})

test("should_default_blank_port_to_22_in_ssh_address", () => {
  assert.equal(sshAddress({ user: "ubuntu", host: "box", port: "" }), "ubuntu@box:22")
})

// --- 私钥识别 ---

const OPENSSH_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjE=\n-----END OPENSSH PRIVATE KEY-----"

test("should_give_no_key_hint_when_key_text_blank", () => {
  assert.equal(privateKeyHint("   "), null)
})

test("should_recognize_complete_openssh_private_key", () => {
  const hint = privateKeyHint(OPENSSH_KEY)
  assert.equal(hint?.tone, "ok")
  assert.match(hint?.text ?? "", /OpenSSH/)
})

test("should_flag_public_key_pasted_in_place_of_private_key", () => {
  assert.equal(privateKeyHint("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA user@laptop")?.tone, "bad")
  assert.equal(privateKeyHint("-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----")?.tone, "bad")
})

test("should_flag_putty_key_format", () => {
  assert.equal(privateKeyHint("PuTTY-User-Key-File-3: ssh-ed25519\nEncryption: none")?.tone, "bad")
})

test("should_warn_when_private_key_is_missing_end_line", () => {
  const hint = privateKeyHint("-----BEGIN RSA PRIVATE KEY-----\nMIIEow")
  assert.equal(hint?.tone, "warn")
  assert.match(hint?.text ?? "", /END/)
})

test("should_warn_when_text_is_not_a_key_at_all", () => {
  assert.equal(privateKeyHint("hello world")?.tone, "warn")
})

test("should_remind_passphrase_when_pem_key_is_encrypted", () => {
  const pem = "-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nAAAA\n-----END RSA PRIVATE KEY-----"
  assert.match(privateKeyHint(pem)?.text ?? "", /口令/)
  assert.match(privateKeyHint("-----BEGIN ENCRYPTED PRIVATE KEY-----\nA\n-----END ENCRYPTED PRIVATE KEY-----")?.text ?? "", /口令/)
})

// --- 结果标题 ---

test("should_have_no_headline_while_job_running", () => {
  assert.equal(resultHeadline(view({ state: "running" }), "ali-prod"), null)
})

test("should_headline_success_with_machine_name", () => {
  assert.deepEqual(resultHeadline(view({ state: "done" }), "ali-prod"), { tone: "ok", title: "ali-prod 已接入" })
})

test("should_headline_cancelled_as_muted", () => {
  assert.equal(resultHeadline(view({ state: "cancelled" }), "x")?.tone, "muted")
})

test("should_count_failing_items_in_headline_when_env_blocked", () => {
  const assessment = {
    verdict: "blocked",
    items: [
      { id: "docker", ok: false, level: "hard" as const, detail: "", fix: null },
      { id: "git", ok: false, level: "hard" as const, detail: "", fix: null },
      { id: "disk", ok: false, level: "soft" as const, detail: "", fix: null },
      { id: "node", ok: true, level: "hard" as const, detail: "", fix: null },
    ],
  }
  const headline = resultHeadline({ ...failed("env_blocked"), assessment }, "x")
  assert.deepEqual(headline, { tone: "bad", title: "环境检查有 2 项不过" })
})

test("should_use_described_title_for_other_failures", () => {
  assert.equal(resultHeadline(failed("host_key_changed"), "x")?.title, describeJobError({ code: "host_key_changed", message: "" }).title)
})

// --- 结果动作 ---

const kinds = (v: EnrollJobView) => resultActions(v).map((action) => action.kind)
const primaries = (v: EnrollJobView) => resultActions(v).filter((action) => action.emphasis === "primary")

test("should_offer_no_result_actions_while_running", () => {
  assert.deepEqual(resultActions(view({ state: "running" })), [])
})

test("should_make_view_machine_primary_when_done_with_node_id", () => {
  const actions = resultActions(view({ state: "done", node_id: 7 }))
  assert.deepEqual(primaries(view({ state: "done", node_id: 7 })).map((a) => [a.kind, a.machineId]), [["view_machine", "7"]])
  assert.ok(actions.some((a) => a.kind === "close"))
})

test("should_have_exactly_one_primary_action_for_every_failure_code", () => {
  const codes = [
    "bundle_missing", "name_taken", "too_many_jobs", "ssh_unreachable", "ssh_auth_failed", "host_key_changed",
    "unsupported_platform", "node_unavailable", "env_blocked", "already_enrolled", "enroll_failed",
    "install_failed", "online_timeout", "something_new",
  ]
  for (const code of codes) assert.equal(primaries(failed(code, "already enrolled name=x node_id=3")).length, 1, code)
})

test("should_make_trust_host_key_primary_when_host_key_changed", () => {
  assert.equal(primaries(failed("host_key_changed"))[0].kind, "trust_host_key")
})

test("should_make_edit_form_primary_when_error_has_no_direct_fix", () => {
  assert.equal(primaries(failed("name_taken"))[0].kind, "edit_form")
})

test("should_offer_reinstall_as_danger_only_when_reinstallable", () => {
  const reinstall = resultActions(failed("online_timeout")).find((a) => a.kind === "reinstall")
  assert.equal(reinstall?.emphasis, "danger")
  assert.ok(!kinds(failed("ssh_auth_failed")).includes("reinstall"))
})

test("should_link_to_existing_machine_when_already_enrolled_message_has_node_id", () => {
  const primary = primaries(failed("already_enrolled", "already enrolled name=x node_id=3"))[0]
  assert.deepEqual([primary.kind, primary.machineId], ["view_machine", "3"])
})

test("should_fall_back_to_edit_form_when_already_enrolled_message_lacks_node_id", () => {
  assert.equal(primaries(failed("already_enrolled", "already enrolled"))[0].kind, "edit_form")
})

test("should_offer_edit_form_and_close_when_cancelled", () => {
  assert.deepEqual(kinds(view({ state: "cancelled" })).sort(), ["close", "edit_form"])
})
