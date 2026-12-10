import assert from "node:assert/strict";
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readlinkSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { defaultBundleDir, guardOutputStreams, runInstallCommand, type InstallDeps } from "../src/install/command.ts";
import type { SupervisorDeps } from "../src/install/supervisor.ts";
import { fail as execFail, fakeProbe } from "./doctor-fakes.ts";
import { FakeControlPlane } from "./fake-control-plane.ts";

const SECRET_TOKEN = "tok-install-secret-9f3a";
const NODE_BIN = "/opt/node/bin/node";

interface Ctx {
  root: string;
  home: string;
  userHome: string;
  bundleDir: string;
  plane: FakeControlPlane;
  server: string;
  out: string[];
  err: string[];
  spawned: string[][];
  systemctlCalls: string[][];
}

function makeBundle(root: string, name: string): string {
  const dir = join(root, "versions-src", name);
  mkdirSync(join(dir, "src"), { recursive: true });
  writeFileSync(join(dir, "src", "cli.ts"), "export {};\n");
  return dir;
}

async function withInstall<T>(body: (ctx: Ctx) => Promise<T>): Promise<T> {
  const root = mkdtempSync(join(tmpdir(), "ogw-install-"));
  const plane = new FakeControlPlane();
  const server = await plane.start();
  try {
    const ctx: Ctx = {
      root,
      home: join(root, "node home", ".open-workd"),
      userHome: join(root, "user home"),
      bundleDir: makeBundle(root, "0.1.0-aaa1111"),
      plane,
      server,
      out: [],
      err: [],
      spawned: [],
      systemctlCalls: [],
    };
    mkdirSync(ctx.userHome, { recursive: true });
    return await body(ctx);
  } finally {
    await plane.stop();
    rmSync(root, { recursive: true, force: true });
  }
}

function supervisorFor(ctx: Ctx): SupervisorDeps {
  return {
    env: {
      uid: 1000,
      username: "tester",
      exec: async (cmd, args) => {
        ctx.systemctlCalls.push([cmd, ...args]);
        if (args.includes("is-system-running")) return { code: 0, stdout: "running\n", stderr: "" };
        if (cmd === "loginctl") return { code: 0, stdout: "Linger=yes\n", stderr: "" };
        return { code: 0, stdout: "", stderr: "" };
      },
    },
    unitDir: (kind) => join(ctx.root, "units", kind),
    spawnDetached: (command, args) => void ctx.spawned.push([command, ...args]),
  };
}

function deps(ctx: Ctx, overrides: Partial<InstallDeps> = {}): InstallDeps {
  return {
    probe: fakeProbe({ now: Date.now() }),
    env: { OPEN_WORKD_HOME: ctx.home, PATH: "/usr/bin" },
    readToken: async () => SECRET_TOKEN,
    bundleDir: ctx.bundleDir,
    homeDir: ctx.userHome,
    supervisor: supervisorFor(ctx),
    write: (text) => ctx.out.push(text),
    writeError: (text) => ctx.err.push(text),
    ...overrides,
  };
}

function args(ctx: Ctx, extra: string[] = []): string[] {
  return ["--server", ctx.server, "--name", "box-1", "--node-bin", NODE_BIN, "--work-dir", join(ctx.root, "work"), ...extra];
}

const lines = (ctx: Ctx): string[] => ctx.out.join("").split("\n").filter(Boolean);
const lineStarting = (ctx: Ctx, prefix: string): string | undefined => lines(ctx).find((line) => line.startsWith(prefix));

test("should_print_steps_enrolled_line_and_exit_0_when_install_succeeds", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    const markers = lines(ctx).filter((line) => line.startsWith("OGW-")).map((line) => line.split(" ").slice(0, 2).join(" "));
    const order = ["OGW-STEP doctor", "OGW-STEP enroll", "OGW-ENROLLED node_id=7", "OGW-STEP supervise", "OGW-STEP done"];
    assert.deepEqual(markers.filter((marker) => order.includes(marker)), order);
  });
});

test("should_exit_3_and_keep_current_link_when_machine_already_enrolled", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    const secondBundle = makeBundle(ctx.root, "0.1.0-bbb2222");
    ctx.out.length = 0;
    const code = await runInstallCommand(args(ctx), deps(ctx, { bundleDir: secondBundle }));
    assert.equal(code, 3);
    assert.match(lineStarting(ctx, "OGW-ERROR") ?? "", /name=box-1 node_id=7/);
    assert.equal(readlinkSync(join(ctx.home, "current")), ctx.bundleDir);
  });
});

test("should_exit_2_and_print_assessment_line_when_doctor_blocked", async () => {
  await withInstall(async (ctx) => {
    const code = await runInstallCommand(args(ctx), deps(ctx, { probe: fakeProbe({ now: Date.now(), nodeVersion: "20.1.0" }) }));
    assert.equal(code, 2);
    const line = lineStarting(ctx, "OGW-ASSESSMENT ");
    assert.ok(line, "missing OGW-ASSESSMENT line");
    const assessment = JSON.parse(line.slice("OGW-ASSESSMENT ".length)) as { verdict: string };
    assert.equal(assessment.verdict, "blocked");
    assert.equal(lineStarting(ctx, "OGW-ENROLLED"), undefined);
    assert.equal(ctx.plane.enrollRequests.length, 0);
  });
});

test("should_exit_5_with_reason_when_enroll_rejected", async () => {
  await withInstall(async (ctx) => {
    ctx.plane.enrollBehavior = { status: 409, body: { detail: "name taken" } };
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 5);
    assert.match(lineStarting(ctx, "OGW-ERROR") ?? "", /already taken/);
    assert.equal(existsSync(join(ctx.home, "current")), false);
  });
});

test("should_resume_with_same_identity_when_previous_enroll_was_unresolved", async () => {
  await withInstall(async (ctx) => {
    // 请求到了控制面但回复丢了:节点留下密钥与未决标记,下一次必须用同一把公钥重试
    const replyLost = (async (input: string | URL | Request, init?: RequestInit) => {
      const response = await fetch(input, init);
      if (String(input instanceof Request ? input.url : input).endsWith("/api/open-workd/enroll")) throw new TypeError("socket hang up");
      return response;
    }) as typeof fetch;
    assert.equal(await runInstallCommand(args(ctx), deps(ctx, { fetchImpl: replyLost })), 5);
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    const [first, second] = ctx.plane.enrollRequests;
    assert.equal(first?.body.public_key, second?.body.public_key);
  });
});

test("should_create_work_dir_when_missing", async () => {
  await withInstall(async (ctx) => {
    const target = join(ctx.root, "does", "not", "exist");
    assert.equal(await runInstallCommand(["--server", ctx.server, "--name", "box-1", "--node-bin", NODE_BIN, "--work-dir", target], deps(ctx)), 0);
    assert.equal(statSync(target).isDirectory(), true);
  });
});

test("should_expand_leading_tilde_in_work_dir_and_handle_spaces", async () => {
  await withInstall(async (ctx) => {
    // [RF-1] 控制面用 shlex.quote 传参,shell 不会展开 ~,安装器自己展开;家目录路径里还带空格
    assert.equal(await runInstallCommand(["--server", ctx.server, "--name", "box-1", "--node-bin", NODE_BIN, "--work-dir", "~/my work"], deps(ctx)), 0);
    assert.equal(statSync(join(ctx.userHome, "my work")).isDirectory(), true);
    assert.equal(existsSync(join(process.cwd(), "~")), false);
  });
});

test("should_never_print_token_when_install_runs", async () => {
  await withInstall(async (ctx) => {
    await runInstallCommand(args(ctx), deps(ctx));
    ctx.plane.enrollBehavior = { status: 401, body: { detail: SECRET_TOKEN } };
    await runInstallCommand(args(ctx), deps(ctx, { env: { OPEN_WORKD_HOME: join(ctx.root, "other home"), PATH: "/usr/bin" } }));
    assert.equal(`${ctx.out.join("")}${ctx.err.join("")}`.includes(SECRET_TOKEN), false);
  });
});

test("should_switch_current_link_atomically_and_remove_incoming_dir", async () => {
  await withInstall(async (ctx) => {
    mkdirSync(join(ctx.home, "incoming"), { recursive: true });
    writeFileSync(join(ctx.home, "incoming", "bundle.tar.gz"), "x");
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    assert.equal(lstatSync(join(ctx.home, "current")).isSymbolicLink(), true);
    assert.equal(readlinkSync(join(ctx.home, "current")), ctx.bundleDir);
    assert.equal(existsSync(join(ctx.home, "incoming")), false);
    assert.equal(existsSync(join(ctx.home, "current.tmp")), false);
  });
});

test("should_write_wrapper_script_with_exec_bit", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    const wrapper = join(ctx.home, "bin", "open-workd");
    assert.ok(statSync(wrapper).mode & 0o111, "wrapper must be executable");
    const text = readFileSync(wrapper, "utf8");
    assert.ok(text.includes(`"${NODE_BIN}"`));
    assert.ok(text.includes(`"${join(ctx.home, "current", "src", "cli.ts")}"`));
  });
});

test("should_force_process_supervisor_when_flag_given", async () => {
  await withInstall(async (ctx) => {
    // [RF-5] 集成测试靠这个开关保证不会写开发机真实的 systemd unit
    assert.equal(await runInstallCommand(args(ctx, ["--supervisor", "process"]), deps(ctx)), 0);
    assert.deepEqual(ctx.spawned, [[NODE_BIN, join(ctx.home, "current", "src", "cli.ts"), "run"]]);
    assert.equal(ctx.systemctlCalls.length, 0);
    assert.equal(readFileSync(join(ctx.home, "supervisor"), "utf8").trim(), "process");
    assert.match(lines(ctx).join("\n"), /\[WARN\].*重启后不会自启/);
  });
});

test("should_record_chosen_supervisor_and_write_user_unit_when_auto", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    assert.equal(readFileSync(join(ctx.home, "supervisor"), "utf8").trim(), "systemd-user");
    assert.ok(existsSync(join(ctx.root, "units", "systemd-user", "open-workd.service")));
  });
});

test("should_exit_1_when_required_arguments_missing", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(["--name", "box-1", "--node-bin", NODE_BIN], deps(ctx)), 1);
    assert.equal(await runInstallCommand(["--server", ctx.server, "--name", "box-1"], deps(ctx)), 1);
  });
});

test("should_exit_1_without_contacting_control_plane_when_token_is_empty", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx, { readToken: async () => "  " })), 1);
    assert.equal(ctx.plane.enrollRequests.length, 0);
  });
});

test("should_exit_1_with_error_line_when_supervisor_install_fails_after_enroll", async () => {
  await withInstall(async (ctx) => {
    const supervisor = supervisorFor(ctx);
    const failing: SupervisorDeps = { ...supervisor, env: { ...supervisor.env, exec: async (cmd, argv) => (argv.includes("enable") ? execFail("unit refused", 1) : supervisor.env.exec(cmd, argv)) } };
    const code = await runInstallCommand(args(ctx), deps(ctx, { supervisor: failing }));
    assert.equal(code, 1);
    assert.ok(lineStarting(ctx, "OGW-ENROLLED"), "enrollment succeeded before the supervisor step");
    assert.match(lineStarting(ctx, "OGW-ERROR") ?? "", /unit refused/);
  });
});

test("should_default_bundle_dir_to_package_root_that_contains_cli_and_package_json", () => {
  // current 软链指向它,ExecStart 再拼 src/cli.ts:少一层或多一层都会让节点起不来(集成联调里真的发生过)
  const root = defaultBundleDir();
  assert.equal(existsSync(join(root, "package.json")), true);
  assert.equal(existsSync(join(root, "src", "cli.ts")), true);
});

test("should_resume_supervisor_without_reenrolling_when_enrolled_but_supervisor_missing", async () => {
  await withInstall(async (ctx) => {
    // 第一次:注册成功,托管步骤失败(机器停在「已注册、未托管」)
    const supervisor = supervisorFor(ctx);
    const failing: SupervisorDeps = { ...supervisor, env: { ...supervisor.env, exec: async (cmd, argv) => (argv.includes("enable") ? execFail("unit refused", 1) : supervisor.env.exec(cmd, argv)) } };
    assert.equal(await runInstallCommand(args(ctx), deps(ctx, { supervisor: failing })), 1);
    assert.equal(existsSync(join(ctx.home, "supervisor")), false);
    ctx.out.length = 0;
    // 第二次(用户点「重新检查并接入」):不能报已接入,也不能重复注册,只补做托管
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    assert.equal(ctx.plane.enrollRequests.length, 1);
    assert.ok(lineStarting(ctx, "OGW-ENROLLED node_id=7"), "resume must still report the node id so the control plane can wait for it");
    assert.equal(readFileSync(join(ctx.home, "supervisor"), "utf8").trim(), "systemd-user");
  });
});

test("should_exit_3_with_reset_hint_when_enrolled_against_a_different_server", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx, ["--supervisor", "process"]), deps(ctx)), 0);
    ctx.out.length = 0;
    // 已经完整装好且连的是另一个控制面:不能静默改连,提示怎么重来
    const code = await runInstallCommand(["--server", "http://other.example:8300", "--name", "box-1", "--node-bin", NODE_BIN, "--work-dir", join(ctx.root, "work")], deps(ctx));
    assert.equal(code, 3);
    assert.match(lineStarting(ctx, "OGW-ERROR") ?? "", /reset/);
  });
});

test("should_ignore_write_errors_on_closed_output_after_guarding_streams", () => {
  // SSH 一断,sshd 会关掉输出管道;下一次 write 触发 EPIPE。没有 error 监听时这会让进程直接崩溃,
  // 注册成功之后的托管步骤就做不完了
  const restore = guardOutputStreams();
  try {
    assert.doesNotThrow(() => process.stdout.emit("error", new Error("write EPIPE")));
    assert.doesNotThrow(() => process.stderr.emit("error", new Error("write EPIPE")));
  } finally {
    restore();
  }
  assert.throws(() => process.stdout.emit("error", new Error("write EPIPE")), /EPIPE/);
});

test("should_replace_existing_identity_and_restart_service_when_reinstall_flag_given", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    ctx.systemctlCalls.length = 0;
    ctx.out.length = 0;
    // 控制台已吊销旧节点:本机身份还在(节点离线时收不到自毁指令),重装必须清掉它重新注册
    const code = await runInstallCommand(args(ctx, ["--reinstall"]), deps(ctx));
    assert.equal(code, 0);
    assert.equal(ctx.plane.enrollRequests.length, 2);
    assert.notEqual(ctx.plane.enrollRequests[0]?.body.public_key, ctx.plane.enrollRequests[1]?.body.public_key);
    assert.ok(ctx.systemctlCalls.some((call) => call.includes("restart")), "the running service must pick up the new identity");
  });
});

test("should_install_normally_when_reinstall_flag_given_on_a_clean_machine", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx, ["--reinstall"]), deps(ctx)), 0);
    assert.equal(ctx.plane.enrollRequests.length, 1);
  });
});

test("should_keep_failing_with_already_enrolled_when_reinstall_flag_absent", async () => {
  await withInstall(async (ctx) => {
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 0);
    assert.equal(await runInstallCommand(args(ctx), deps(ctx)), 3);
    assert.equal(ctx.plane.enrollRequests.length, 1);
  });
});
