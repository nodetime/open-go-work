import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { chooseSupervisor, installSupervisor, renderUnit, type ServiceSpec, type SupervisorDeps, type SupervisorEnv } from "../src/install/supervisor.ts";

interface EnvOptions {
  uid?: number;
  systemState?: string;
  userState?: string;
  linger?: boolean;
}

/** systemctl / loginctl answers a machine would give; every call is recorded. */
function fakeEnv(options: EnvOptions = {}): SupervisorEnv & { calls: string[][] } {
  const calls: string[][] = [];
  return {
    calls,
    uid: options.uid ?? 1000,
    username: "tester",
    exec: async (cmd, args) => {
      calls.push([cmd, ...args]);
      if (cmd === "systemctl" && args[0] === "--user" && args[1] === "is-system-running") {
        return { code: 0, stdout: `${options.userState ?? "running"}\n`, stderr: "" };
      }
      if (cmd === "systemctl" && args[0] === "is-system-running") {
        return { code: 0, stdout: `${options.systemState ?? "running"}\n`, stderr: "" };
      }
      if (cmd === "loginctl") {
        return { code: 0, stdout: `Linger=${options.linger === false ? "no" : "yes"}\n`, stderr: "" };
      }
      return { code: 0, stdout: "", stderr: "" };
    },
  };
}

const SPEC: ServiceSpec = {
  nodeBin: "/opt/node/bin/node",
  cliPath: "/home/tester/.open-workd/current/src/cli.ts",
  home: "/home/tester/.open-workd",
  pathEnv: "/opt/node/bin:/usr/bin",
};

test("should_choose_system_unit_when_root_and_systemd_running", async () => {
  assert.equal(await chooseSupervisor(fakeEnv({ uid: 0 })), "systemd-system");
});

test("should_treat_degraded_systemd_as_available_when_choosing", async () => {
  assert.equal(await chooseSupervisor(fakeEnv({ uid: 0, systemState: "degraded" })), "systemd-system");
});

test("should_choose_user_unit_when_non_root_with_linger", async () => {
  assert.equal(await chooseSupervisor(fakeEnv()), "systemd-user");
});

test("should_fall_back_to_process_when_user_systemd_has_no_linger", async () => {
  assert.equal(await chooseSupervisor(fakeEnv({ linger: false })), "process");
});

test("should_fall_back_to_process_when_root_but_systemd_is_not_running", async () => {
  assert.equal(await chooseSupervisor(fakeEnv({ uid: 0, systemState: "offline" })), "process");
});

test("should_render_unit_with_path_and_exec_start", () => {
  const unit = renderUnit("systemd-system", SPEC);
  assert.match(unit, /^ExecStart=\/opt\/node\/bin\/node \/home\/tester\/\.open-workd\/current\/src\/cli\.ts run$/m);
  assert.match(unit, /^Environment="PATH=\/opt\/node\/bin:\/usr\/bin"$/m);
  assert.match(unit, /^Environment=OPEN_WORKD_HOME=\/home\/tester\/\.open-workd$/m);
  // 只在崩溃时拉起:run 在被吊销/收到信号时正常退出(0),不能被 systemd 每 5 秒拉一次;
  // 被拒(3)、被新实例顶替(4)、协议不兼容(5)、库被拒(6)要人处理,重启没有意义
  assert.match(unit, /^Restart=on-failure$/m);
  assert.match(unit, /^RestartPreventExitStatus=3 4 5 6$/m);
  // 其余永久性故障(如 1)也不能无限循环:5 分钟内启动超过 10 次就停下
  assert.match(unit, /^StartLimitIntervalSec=300$/m);
  assert.match(unit, /^StartLimitBurst=10$/m);
  assert.match(unit, /^WantedBy=multi-user\.target$/m);
  assert.match(renderUnit("systemd-user", SPEC), /^WantedBy=default\.target$/m);
});

test("should_quote_paths_with_spaces_in_exec_start", () => {
  const unit = renderUnit("systemd-user", { ...SPEC, nodeBin: "/opt/my node/bin/node", cliPath: "/home/a b/.open-workd/current/src/cli.ts" });
  assert.match(unit, /^ExecStart="\/opt\/my node\/bin\/node" "\/home\/a b\/\.open-workd\/current\/src\/cli\.ts" run$/m);
});

function depsWith(env: SupervisorEnv, unitRoot: string): SupervisorDeps & { spawned: { command: string; args: string[]; logFile: string }[] } {
  const spawned: { command: string; args: string[]; logFile: string }[] = [];
  return {
    env,
    unitDir: (kind) => join(unitRoot, kind),
    spawnDetached: (command, args, options) => void spawned.push({ command, args, logFile: options.logFile }),
    spawned,
  };
}

test("should_write_unit_and_enable_now_when_installing_system_unit", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const env = fakeEnv({ uid: 0 });
    const result = await installSupervisor("systemd-system", SPEC, depsWith(env, root));
    assert.equal(result.kind, "systemd-system");
    assert.equal(result.warning, undefined);
    assert.equal(readFileSync(join(root, "systemd-system", "open-workd.service"), "utf8"), renderUnit("systemd-system", SPEC));
    assert.deepEqual(env.calls.filter((call) => call.includes("enable")), [["systemctl", "enable", "--now", "open-workd.service"]]);
    assert.ok(env.calls.some((call) => call.join(" ") === "systemctl daemon-reload"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("should_use_user_scope_flag_when_installing_user_unit", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const env = fakeEnv();
    await installSupervisor("systemd-user", SPEC, depsWith(env, root));
    assert.ok(env.calls.some((call) => call.join(" ") === "systemctl --user daemon-reload"));
    assert.ok(env.calls.some((call) => call.join(" ") === "systemctl --user enable --now open-workd.service"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("should_throw_with_stderr_when_systemctl_enable_fails", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const env = fakeEnv({ uid: 0 });
    const failing: SupervisorEnv = { ...env, exec: async (cmd, args) => (args.includes("enable") ? { code: 1, stdout: "", stderr: "Failed to enable unit: access denied" } : env.exec(cmd, args)) };
    await assert.rejects(installSupervisor("systemd-system", SPEC, depsWith(failing, root)), /access denied/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("should_return_reboot_warning_when_using_process", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const deps = depsWith(fakeEnv(), root);
    const result = await installSupervisor("process", SPEC, deps);
    assert.equal(result.kind, "process");
    assert.match(result.warning ?? "", /重启后不会自启/);
    assert.deepEqual(deps.spawned.map((entry) => [entry.command, entry.args]), [[SPEC.nodeBin, [SPEC.cliPath, "run"]]]);
    assert.ok(deps.spawned[0]?.logFile.endsWith("node.log"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("should_restart_service_after_enable_when_restart_requested", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const env = fakeEnv();
    // 重装:旧进程还在跑旧身份,enable --now 对已在运行的服务什么都不做,必须显式 restart
    await installSupervisor("systemd-user", SPEC, depsWith(env, root), { restart: true });
    const lines = env.calls.map((call) => call.join(" "));
    assert.ok(lines.indexOf("systemctl --user restart open-workd.service") > lines.indexOf("systemctl --user enable --now open-workd.service"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("should_not_restart_service_when_restart_not_requested", async () => {
  const root = mkdtempSync(join(tmpdir(), "ogw-sup-"));
  try {
    const env = fakeEnv();
    await installSupervisor("systemd-user", SPEC, depsWith(env, root));
    assert.equal(env.calls.some((call) => call.includes("restart")), false);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
