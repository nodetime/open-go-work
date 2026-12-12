import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import { AssessmentSchema } from "@ogw/open-workd-protocol";
import { runDoctor } from "../src/doctor/run.ts";
import { fail, fakeProbe, ok, type FakeOptions } from "./doctor-fakes.ts";

const GIB = 1024 ** 3;
const NOW = Date.parse("2026-12-10T00:00:00Z");

async function assess(
  options: FakeOptions = {},
  extra: { server?: string; claudeCommand?: string } = {},
) {
  return runDoctor({ probe: fakeProbe(options), workDir: "/work", server: extra.server, claudeCommand: extra.claudeCommand });
}

function item(result: Awaited<ReturnType<typeof assess>>, id: string) {
  const found = result.items.find((entry) => entry.id === id);
  assert.ok(found, `missing item ${id}`);
  return found;
}

let healthyServer: Server;
let skewedServer: Server;
let healthyUrl = "";
let skewedUrl = "";

before(async () => {
  const listen = (server: Server) =>
    new Promise<string>((resolve) => {
      server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${(server.address() as AddressInfo).port}`));
    });
  healthyServer = createServer((_req, res) => {
    res.setHeader("Date", new Date(NOW + 5_000).toUTCString());
    res.end("ok");
  });
  skewedServer = createServer((_req, res) => {
    res.setHeader("Date", new Date(NOW + 300_000).toUTCString());
    res.end("ok");
  });
  healthyUrl = await listen(healthyServer);
  skewedUrl = await listen(skewedServer);
});
after(() => {
  healthyServer.close();
  skewedServer.close();
});

test("should return ready when every check passes", async () => {
  const result = await assess({}, { server: healthyUrl });
  assert.equal(result.verdict, "ready");
  assert.equal(result.items.length, 15);
  assert.ok(result.items.every((entry) => entry.ok));
});

test("should use the specified ids and levels", async () => {
  const result = await assess();
  const hard = ["os", "node", "docker", "compose", "docker_permission", "control_plane", "clock", "work_dir"];
  const soft = ["docker_rootless", "claude", "git", "disk", "memory", "supervisor", "pty"];
  assert.deepEqual(result.items.filter((e) => e.level === "hard").map((e) => e.id), hard);
  assert.deepEqual(result.items.filter((e) => e.level === "soft").map((e) => e.id), soft);
});

test("should validate output against the protocol Assessment schema", async () => {
  const result = await assess({ nodeVersion: "23.0.0" });
  assert.equal(AssessmentSchema.safeParse(result).success, true);
});

test("should block when node major is 23", async () => {
  const result = await assess({ nodeVersion: "23.9.0" });
  assert.equal(result.verdict, "blocked");
  assert.equal(item(result, "node").ok, false);
  assert.ok(item(result, "node").fix);
});

test("should pass node check when major is 24", async () => {
  assert.equal(item(await assess({ nodeVersion: "24.0.0" }), "node").ok, true);
});

test("should block when docker daemon is unreachable", async () => {
  const result = await assess({
    exec: { docker: (args) => (args[0] === "compose" ? ok("Docker Compose version v2.29.1") : fail("Cannot connect")) },
  });
  assert.equal(result.verdict, "blocked");
  assert.equal(item(result, "docker").ok, false);
  assert.equal(item(result, "docker_permission").ok, false);
});

test("should fail docker check when version output lacks Server", async () => {
  const result = await assess({
    exec: { docker: (args) => (args[0] === "version" ? ok('{"Client":{}}') : ok("x")) },
  });
  assert.equal(item(result, "docker").ok, false);
});

test("should fail compose when major is 1", async () => {
  const result = await assess({
    exec: { docker: (args) => (args[0] === "compose" ? ok("docker-compose version 1.29.2") : ok('{"Server":{}}')) },
  });
  assert.equal(item(result, "compose").ok, false);
});

test("should fail docker_permission when docker info exits nonzero", async () => {
  const result = await assess({
    exec: {
      docker: (args) =>
        args[0] === "info" && args.length === 1 ? fail("permission denied") : args[0] === "version" ? ok('{"Server":{}}') : ok("Docker Compose version v2.1.0"),
    },
  });
  const entry = item(result, "docker_permission");
  assert.equal(entry.ok, false);
  assert.match(entry.fix ?? "", /docker/);
});

test("should be conditional when docker is rootful only", async () => {
  const result = await assess({
    exec: {
      docker: (args) => {
        if (args.includes("{{json .SecurityOptions}}")) return ok('["name=seccomp,profile=builtin"]');
        if (args[0] === "version") return ok('{"Server":{}}');
        if (args[0] === "compose") return ok("Docker Compose version v2.29.1");
        return ok("/var/lib/docker");
      },
    },
  });
  assert.equal(result.verdict, "conditional");
  assert.equal(item(result, "docker_rootless").ok, false);
  assert.equal(item(result, "docker_rootless").level, "soft");
});

test("should block on unsupported platform", async () => {
  assert.equal(item(await assess({ platform: "win32" }), "os").ok, false);
});

test("should block on unsupported arch", async () => {
  assert.equal(item(await assess({ arch: "ia32" }), "os").ok, false);
});

test("should fail os when glibc is older than 2.28", async () => {
  const result = await assess({ exec: { ldd: () => ok("ldd (GNU libc) 2.17\n") } });
  assert.equal(item(result, "os").ok, false);
});

test("should fail os when libc is musl", async () => {
  const result = await assess({ exec: { ldd: () => ({ code: 1, stdout: "", stderr: "musl libc (x86_64)\nVersion 1.2.4\n" }) } });
  assert.equal(item(result, "os").ok, false);
});

test("should pass os on macOS without glibc check", async () => {
  const result = await assess({ platform: "darwin", arch: "arm64", exec: { ldd: () => fail() } });
  assert.equal(item(result, "os").ok, true);
});

test("should warn when claude is missing", async () => {
  const result = await assess({ exec: { claude: () => fail("ENOENT", -1) } });
  assert.equal(item(result, "claude").ok, false);
  assert.equal(result.verdict, "conditional");
});

test("should fail claude when version is below 2.1", async () => {
  const result = await assess({ exec: { claude: () => ok("2.0.9 (Claude Code)") } });
  assert.equal(item(result, "claude").ok, false);
});

test("should report the full claude version, patch included, in the check detail", async () => {
  const result = await assess({ exec: { claude: () => ok("2.1.341 (Claude Code)") } });
  assert.equal(item(result, "claude").detail, "claude 2.1.341");
});

test("should check the configured claude command, not whatever is first on PATH", async () => {
  const custom = "/opt/cc/bin/claude";
  const result = await assess(
    { exec: { claude: () => fail("ENOENT", -1), [custom]: () => ok("2.1.346 (Claude Code)") } },
    { claudeCommand: custom },
  );
  assert.equal(item(result, "claude").ok, true);
  assert.equal(item(result, "claude").detail, `${custom} 2.1.346`);
});

test("should fail git when version is below 2.0", async () => {
  const result = await assess({ exec: { git: () => ok("git version 1.8.3") } });
  assert.equal(item(result, "git").ok, false);
});

test("should fail disk when work dir has less than 10 GiB", async () => {
  const result = await assess({ free: 9 * GIB });
  assert.equal(item(result, "disk").ok, false);
});

test("should skip docker dir for disk when DockerRootDir is unavailable", async () => {
  const result = await assess({
    exec: {
      docker: (args) => (args.includes("{{.DockerRootDir}}") ? fail("no daemon") : ok('{"Server":{}}')),
    },
  });
  assert.equal(item(result, "disk").ok, true);
});

test("should fail memory when total is below 4 GiB", async () => {
  assert.equal(item(await assess({ totalMem: 2 * GIB }), "memory").ok, false);
});

test("should fail supervisor when linger is disabled", async () => {
  const result = await assess({ exec: { loginctl: () => ok("Linger=no\n") } });
  assert.equal(item(result, "supervisor").ok, false);
});

test("should fail supervisor when systemctl user is unavailable", async () => {
  const result = await assess({ exec: { systemctl: () => fail("no bus") } });
  assert.equal(item(result, "supervisor").ok, false);
});

test("should_pass_supervisor_when_root_and_system_systemd_running", async () => {
  // root 的托管是系统级单元:不看 systemd user,也不要求 linger
  const result = await assess({
    username: "root",
    exec: { systemctl: (args) => (args[0] === "is-system-running" ? ok("running\n") : fail("no user bus")), loginctl: () => ok("Linger=no\n") },
  });
  assert.equal(item(result, "supervisor").ok, true);
  assert.match(item(result, "supervisor").detail, /系统级/);
});

test("should_fail_supervisor_with_fix_when_root_and_systemd_unavailable", async () => {
  const result = await assess({ username: "root", exec: { systemctl: () => fail("System has not been booted with systemd") } });
  assert.equal(item(result, "supervisor").ok, false);
  assert.ok(item(result, "supervisor").fix);
});

test("should_pass_pty_when_native_module_loads", async () => {
  const result = await assess();
  assert.equal(item(result, "pty").ok, true);
});

test("should_warn_pty_as_soft_check_when_native_module_fails_to_load", async () => {
  const result = await assess({ ptyLoadError: "Error: GLIBC_2.34 not found" });
  assert.equal(item(result, "pty").ok, false);
  assert.equal(item(result, "pty").level, "soft");
  assert.match(item(result, "pty").detail, /终端不可用/);
  assert.match(item(result, "pty").detail, /GLIBC_2\.34/);
  // 软性检查:只降级为 conditional,不阻塞接管
  assert.equal(result.verdict, "conditional");
});

test("should pass supervisor on macOS", async () => {
  const result = await assess({ platform: "darwin", exec: { systemctl: () => fail() } });
  assert.equal(item(result, "supervisor").ok, true);
});

test("should skip control_plane and clock when no server is given", async () => {
  const result = await assess();
  for (const id of ["control_plane", "clock"]) {
    assert.equal(item(result, id).ok, true);
    assert.equal(item(result, id).detail, "未指定控制面,跳过");
  }
});

test("should pass control_plane and clock when server is reachable with small skew", async () => {
  const result = await assess({}, { server: healthyUrl });
  assert.equal(item(result, "control_plane").ok, true);
  assert.equal(item(result, "clock").ok, true);
});

test("should fail clock when skew is 60 seconds or more", async () => {
  const result = await assess({}, { server: skewedUrl });
  assert.equal(item(result, "control_plane").ok, true);
  assert.equal(item(result, "clock").ok, false);
  assert.equal(result.verdict, "blocked");
});

test("should fail control_plane when server is unreachable", async () => {
  const result = await runDoctor({
    probe: fakeProbe(),
    workDir: "/work",
    server: "http://127.0.0.1:1",
  });
  assert.equal(item(result, "control_plane").ok, false);
  assert.equal(item(result, "clock").ok, false);
});

test("should fail work_dir when it is not accessible", async () => {
  const result = await assess({ accessOk: false });
  assert.equal(item(result, "work_dir").ok, false);
  assert.equal(result.verdict, "blocked");
});

test("should not attach fix to passing items", async () => {
  const result = await assess();
  assert.ok(result.items.every((entry) => entry.fix === undefined));
});

test("should turn a throwing check into a failed item when probe throws", async () => {
  const probe = fakeProbe();
  probe.totalMem = () => {
    throw new Error("kaboom");
  };
  const result = await runDoctor({ probe, workDir: "/work" });
  assert.equal(item(result, "memory").ok, false);
  assert.match(item(result, "memory").detail, /检查执行失败: kaboom/);
  assert.equal(result.items.length, 15);
});

test("should block when a hard check throws", async () => {
  const probe = fakeProbe();
  probe.nodeVersion = () => {
    throw new Error("no version");
  };
  assert.equal((await runDoctor({ probe, workDir: "/work" })).verdict, "blocked");
});

test("should keep the server path prefix when requesting health", async () => {
  const urls: string[] = [];
  const fetchImpl = (async (input: URL | string) => {
    urls.push(String(input));
    return new Response("ok", { headers: { date: new Date(NOW).toUTCString() } });
  }) as typeof fetch;
  await runDoctor({ probe: fakeProbe(), workDir: "/work", server: "http://h/ogw", fetchImpl });
  assert.deepEqual(urls, ["http://h/ogw/health"]);
});
