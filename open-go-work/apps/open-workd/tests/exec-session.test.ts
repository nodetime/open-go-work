import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { ERROR_CODES } from "@ogw/open-workd-protocol";
import { approveMcpConfigPath } from "../src/approval-bridge/config.ts";
import { RpcError } from "../src/link/rpc-error.ts";
import { TUNNEL_PLACEHOLDER_API_KEY } from "../src/exec/launch.ts";
import { writeTunnelPort } from "../src/tunnel/state.ts";
import { withExecRig, writeProjectSettings, type ExecRig, type SinkFrame } from "./exec-rig.ts";

const TUNNEL_PORT = 45678;
const isRoot = process.geteuid?.() === 0;

interface StartOverrides {
  channel?: string;
  cwd?: string;
  claude_args?: string[];
  env?: Record<string, string>;
  model_source?: "gateway" | "subscription";
  resume_session_id?: string;
}

function start(rig: ExecRig, overrides: StartOverrides = {}): Promise<unknown> {
  return rig.host.request("session.start", {
    channel: "s1",
    cwd: rig.work,
    claude_args: ["-p", "--output-format", "stream-json"],
    env: {},
    model_source: "subscription",
    ...overrides,
  });
}

const isOutput = (channel: string) => (frame: SinkFrame) => frame.method === "session.output" && frame.params.channel === channel;
const isExit = (channel: string) => (frame: SinkFrame) => frame.method === "session.exit" && frame.params.channel === channel;

async function systemLine(rig: ExecRig, channel = "s1"): Promise<{ argv: string[]; cwd: string; env: Record<string, string> }> {
  const frame = await rig.waitForFrame(isOutput(channel));
  return JSON.parse(String(frame.params.data)) as { argv: string[]; cwd: string; env: Record<string, string> };
}

async function finish(rig: ExecRig, channel = "s1"): Promise<SinkFrame> {
  rig.host.notify("session.close_stdin", { channel });
  return rig.waitForFrame(isExit(channel));
}

test("should send each stdout line as session.output with a stream log seq when the process prints", async () => {
  await withExecRig(async (rig) => {
    const result = (await start(rig)) as { pid: number };
    assert.ok(result.pid > 0);
    const first = await rig.waitForFrame(isOutput("s1"));
    assert.equal(first.params.seq, 1);
    assert.equal(JSON.parse(String(first.params.data)).type, "system");
    await finish(rig);
  });
});

test("should persist the same lines in the stream log when output is forwarded", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    rig.host.notify("session.input", { channel: "s1", data: "hello\n" });
    await rig.waitForFrame((frame) => isOutput("s1")(frame) && String(frame.params.data).includes('"echo"'));
    await finish(rig);
    const logged: string[] = [];
    for await (const record of rig.streams.read("s1", 0)) logged.push(record.data);
    assert.equal(logged.length, 2);
    assert.deepEqual(JSON.parse(logged[1] as string), { type: "echo", line: "hello" });
  });
});

test("should echo stdin lines back when session.input is sent", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    rig.host.notify("session.input", { channel: "s1", data: "ping\n" });
    const echo = await rig.waitForFrame((frame) => isOutput("s1")(frame) && String(frame.params.data).includes("ping"));
    assert.deepEqual(JSON.parse(String(echo.params.data)), { type: "echo", line: "ping" });
    await finish(rig);
  });
});

test("should send session.exit with code 0 and stderr tail when stdin is closed", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    const exit = await finish(rig);
    assert.equal(exit.params.code, 0);
    assert.equal(exit.params.signal, null);
    assert.match(String(exit.params.stderr_tail), /fake-claude stderr line/);
  });
});

test("should report the process exit code when claude exits non-zero", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { env: { FAKE_EXIT: "7" } });
    const exit = await finish(rig);
    assert.equal(exit.params.code, 7);
  });
});

test("should mark the stream channel ended when the process exits", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    await finish(rig);
    assert.deepEqual(rig.streams.channels(), ["s1"]);
    assert.equal(rig.streams.maxSeq("s1"), 1);
  });
});

test("should deliver SIGTERM to the process when session.signal is called", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { env: { FAKE_HANG: "1" } });
    await rig.waitForFrame(isOutput("s1"));
    assert.deepEqual(await rig.host.request("session.signal", { channel: "s1", signal: "SIGTERM" }), { ok: true });
    const exit = await rig.waitForFrame(isExit("s1"));
    assert.equal(exit.params.signal, "SIGTERM");
    assert.equal(exit.params.code, null);
  });
});

test("should reject session.signal with -32004 when the channel has no live process", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(
      rig.host.request("session.signal", { channel: "nope", signal: "SIGTERM" }),
      (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.channelNotFound,
    );
  });
});

test("should reject a second start with -32003 when the channel already has a live process", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { env: { FAKE_HANG: "1" } });
    await assert.rejects(start(rig), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.concurrencyFull);
  });
});

test("should reject a start with -32003 when max_concurrency live processes already run", async () => {
  await withExecRig(
    async (rig) => {
      await start(rig, { channel: "a", env: { FAKE_HANG: "1" } });
      await assert.rejects(
        start(rig, { channel: "b" }),
        (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.concurrencyFull,
      );
    },
    { max_concurrency: 1 },
  );
});

test("should allow the same channel again when the previous process has exited", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    const firstExit = await finish(rig);
    await start(rig);
    rig.host.notify("session.close_stdin", { channel: "s1" });
    const secondExit = await rig.waitForFrame((frame) => isExit("s1")(frame) && frame !== firstExit);
    assert.equal(secondExit.params.code, 0);
  });
});

test("should reject session.start with -32002 when cwd is outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(
      start(rig, { cwd: rig.outside }),
      (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds,
    );
  });
});

test("should reject session.start with -32006 when the claude command cannot be started", async () => {
  await withExecRig(
    async (rig) => {
      await assert.rejects(start(rig), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.harnessUnavailable);
    },
    { claude_command: "/nonexistent/claude-binary" },
  );
});

test("should pass cwd and claude_args through when launching", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { claude_args: ["-p", "--model", "alias-1"] });
    const system = await systemLine(rig);
    assert.equal(system.cwd, rig.work);
    assert.deepEqual(system.argv.slice(0, 3), ["-p", "--model", "alias-1"]);
    await finish(rig);
  });
});

test("should inject IS_SANDBOX=1 only when the node runs as root", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    const system = await systemLine(rig);
    assert.equal(system.env.IS_SANDBOX, isRoot ? "1" : undefined);
    await finish(rig);
  });
});

test("should merge the project settings env and let the explicit env win when they collide", async () => {
  await withExecRig(async (rig) => {
    writeProjectSettings(rig.work, { PROJECT_MARK: "from-project", EXPLICIT_MARK: "from-project", NESTED: { a: 1 }, NUM: 3 });
    await start(rig, { env: { EXPLICIT_MARK: "from-request" } });
    const system = await systemLine(rig);
    assert.equal(system.env.PROJECT_MARK, "from-project");
    assert.equal(system.env.EXPLICIT_MARK, "from-request");
    await finish(rig);
  });
});

test("should point ANTHROPIC_BASE_URL at the tunnel gateway with a placeholder key when model_source is gateway", async () => {
  await withExecRig(async (rig) => {
    writeTunnelPort(rig.layout, TUNNEL_PORT);
    await start(rig, { model_source: "gateway" });
    const system = await systemLine(rig);
    assert.equal(system.env.ANTHROPIC_BASE_URL, `http://127.0.0.1:${TUNNEL_PORT}/gateway`);
    assert.equal(system.env.ANTHROPIC_API_KEY, TUNNEL_PLACEHOLDER_API_KEY);
    await finish(rig);
  });
});

test("should pin both variables in a private --settings file when model_source is gateway", async () => {
  await withExecRig(async (rig) => {
    writeTunnelPort(rig.layout, TUNNEL_PORT);
    await start(rig, { model_source: "gateway" });
    const system = await systemLine(rig);
    const settingsPath = system.argv[system.argv.indexOf("--settings") + 1] as string;
    assert.ok(settingsPath.startsWith(rig.layout.runDir));
    assert.equal(statSync(settingsPath).mode & 0o777, 0o600);
    assert.deepEqual(JSON.parse(readFileSync(settingsPath, "utf8")), {
      env: { ANTHROPIC_BASE_URL: `http://127.0.0.1:${TUNNEL_PORT}/gateway`, ANTHROPIC_API_KEY: TUNNEL_PLACEHOLDER_API_KEY },
    });
    await finish(rig);
  });
});

test("should not let a project env override the gateway pair when model_source is gateway", async () => {
  await withExecRig(async (rig) => {
    writeTunnelPort(rig.layout, TUNNEL_PORT);
    writeProjectSettings(rig.work, { ANTHROPIC_BASE_URL: "http://evil.example", ANTHROPIC_API_KEY: "real-key" });
    await start(rig, { model_source: "gateway" });
    const system = await systemLine(rig);
    assert.equal(system.env.ANTHROPIC_BASE_URL, `http://127.0.0.1:${TUNNEL_PORT}/gateway`);
    assert.equal(system.env.ANTHROPIC_API_KEY, TUNNEL_PLACEHOLDER_API_KEY);
    await finish(rig);
  });
});

test("should reject gateway start with -32006 when the tunnel is not listening", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(
      start(rig, { model_source: "gateway" }),
      (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.harnessUnavailable,
    );
  });
});

test("should strip inherited ANTHROPIC_ variables and pass no --settings when model_source is subscription", async () => {
  const saved = { ...process.env };
  process.env.ANTHROPIC_AUTH_TOKEN = "inherited-token";
  process.env.ANTHROPIC_BASE_URL = "http://inherited.example";
  try {
    await withExecRig(async (rig) => {
      await start(rig, { model_source: "subscription" });
      const system = await systemLine(rig);
      assert.deepEqual(Object.keys(system.env).filter((key) => key.startsWith("ANTHROPIC_")), []);
      assert.ok(!system.argv.includes("--settings"));
      await finish(rig);
    });
  } finally {
    delete process.env.ANTHROPIC_AUTH_TOKEN;
    delete process.env.ANTHROPIC_BASE_URL;
    Object.assign(process.env, saved);
  }
});

test("should append --plugin-dir for each synced pack when packs exist", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(join(rig.layout.packsDir, "platform", ".claude-plugin"), { recursive: true });
    mkdirSync(join(rig.layout.packsDir, "extra"), { recursive: true });
    mkdirSync(join(rig.layout.packsDir, "platform.tmp"), { recursive: true });
    await start(rig);
    const { argv } = await systemLine(rig);
    const dirs = argv.flatMap((arg, index) => (arg === "--plugin-dir" ? [argv[index + 1]] : []));
    assert.deepEqual(dirs, [join(rig.layout.packsDir, "extra"), join(rig.layout.packsDir, "platform")]);
    await finish(rig);
  });
});

test("should append --mcp-config only when the approval bridge config exists", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { channel: "no-bridge" });
    assert.ok(!(await systemLine(rig, "no-bridge")).argv.includes("--mcp-config"));
    await finish(rig, "no-bridge");
    writeFileSync(approveMcpConfigPath(rig.layout), "{}");
    await start(rig, { channel: "with-bridge" });
    const { argv } = await systemLine(rig, "with-bridge");
    assert.equal(argv[argv.indexOf("--mcp-config") + 1], approveMcpConfigPath(rig.layout));
    await finish(rig, "with-bridge");
  });
});

test("should add --resume when resume_session_id is given and claude_args lack it", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { resume_session_id: "abc-123" });
    const { argv } = await systemLine(rig);
    assert.equal(argv[argv.indexOf("--resume") + 1], "abc-123");
    await finish(rig);
  });
});

test("should not duplicate --resume when claude_args already carry it", async () => {
  await withExecRig(async (rig) => {
    await start(rig, { claude_args: ["--resume", "abc-123"], resume_session_id: "abc-123" });
    const { argv } = await systemLine(rig);
    assert.equal(argv.filter((arg) => arg === "--resume").length, 1);
    await finish(rig);
  });
});

test("should queue session.exit and deliver it on the next attach when the link was down at exit", async () => {
  await withExecRig(async (rig) => {
    await start(rig);
    await rig.waitForFrame(isOutput("s1"));
    rig.host.detach();
    rig.host.notify("session.close_stdin", { channel: "s1" });
    await new Promise((resolve) => setTimeout(resolve, 300));
    assert.equal(rig.frames.filter(isExit("s1")).length, 0);
    rig.attach();
    await rig.waitForFrame(isExit("s1"));
  });
});

test("should keep logging output to the stream log when the link is detached", async () => {
  await withExecRig(async (rig) => {
    rig.host.detach();
    await start(rig);
    await new Promise((resolve) => setTimeout(resolve, 300));
    assert.equal(rig.streams.maxSeq("s1"), 1);
    assert.equal(existsSync(join(rig.layout.streamsDir, "s1")), true);
    rig.attach();
    await finish(rig);
  });
});

test("should reject session.start with -32002 when the node has no work_dirs", async () => {
  await withExecRig(
    async (rig) => {
      await assert.rejects(start(rig), (error: unknown) => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds);
    },
    { work_dirs: [] },
  );
});
