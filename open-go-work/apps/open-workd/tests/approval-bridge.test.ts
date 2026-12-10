import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, statSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { approveMcpConfigPath, writeApproveMcpConfig } from "../src/approval-bridge/config.ts";
import { serve, type BridgeHttp, type Verdict } from "../src/approval-bridge/serve.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { writeTunnelPort } from "../src/tunnel/state.ts";

class FakeHttp implements BridgeHttp {
  posts: Record<string, unknown>[] = [];
  polls: { id: number; wait: number }[] = [];
  private readonly verdict: Verdict;
  private readonly fail: boolean;
  constructor(verdict: Verdict = { behavior: "deny", message: "用户已拒绝" }, fail = false) {
    this.verdict = verdict;
    this.fail = fail;
  }
  async post(body: Record<string, unknown>): Promise<{ id: number }> {
    if (this.fail) throw new Error("connection refused");
    this.posts.push(body);
    return { id: 7 };
  }
  async poll(id: number, wait: number): Promise<Verdict> {
    if (this.fail) throw new Error("poll failed");
    this.polls.push({ id, wait });
    return this.verdict;
  }
}

async function* lines(...messages: unknown[]): AsyncGenerator<string> {
  for (const message of messages) yield JSON.stringify(message);
}

async function run(http: BridgeHttp, sessionId: string, ...messages: unknown[]): Promise<Record<string, any>[]> {
  const out: Record<string, any>[] = [];
  await serve(lines(...messages), { http, send: (m) => void out.push(m), sessionId });
  return out;
}

const call = (toolName: string, input: unknown) => ({ method: "tools/call", id: 2, params: { arguments: { tool_name: toolName, input } } });

test("should declare server name when initialize arrives", async () => {
  const out = await run(new FakeHttp(), "", { method: "initialize", id: 1 });
  assert.equal(out[0]!.result.serverInfo.name, "open-go-work-pilot");
  assert.equal(out[0]!.result.protocolVersion, "2025-06-18");
});

test("should declare the approve tool when tools/list arrives", async () => {
  const out = await run(new FakeHttp(), "", { method: "tools/list", id: 2 });
  const tool = out[0]!.result.tools[0];
  assert.equal(tool.name, "approve");
  assert.deepEqual(tool.inputSchema.required, ["tool_name"]);
});

test("should return the verdict behavior when approval is allowed", async () => {
  const http = new FakeHttp({ behavior: "allow", message: "用户已批准" });
  const out = await run(http, "", { method: "initialize", id: 1 }, call("Write", { file_path: "/tmp/a" }));
  assert.equal(JSON.parse(out.at(-1)!.result.content[0].text).behavior, "allow");
});

test("should submit tool_name and input when a call arrives", async () => {
  const http = new FakeHttp();
  await run(http, "", call("Write", { file_path: "/tmp/a" }));
  assert.equal(http.posts[0]!.tool_name, "Write");
  assert.deepEqual(http.posts[0]!.input, { file_path: "/tmp/a" });
});

test("should long-poll once for 105 seconds when waiting for the verdict", async () => {
  const http = new FakeHttp();
  await run(http, "", call("Write", {}));
  assert.deepEqual(http.polls, [{ id: 7, wait: 105 }]);
});

test("should deny without hanging when the channel is down", async () => {
  const out = await run(new FakeHttp(undefined, true), "", call("Write", {}));
  const verdict = JSON.parse(out.at(-1)!.result.content[0].text);
  assert.equal(verdict.behavior, "deny");
  assert.match(verdict.message, /不可达/);
});

test("should not respond when a notification arrives", async () => {
  const out = await run(new FakeHttp(), "", { method: "notifications/initialized" });
  assert.deepEqual(out, []);
});

test("should pass the host session id when submitting", async () => {
  const http = new FakeHttp();
  await run(http, "sid-from-env", call("Write", {}));
  assert.equal(http.posts[0]!.session_id, "sid-from-env");
});

test("should send an empty session id when none is provided", async () => {
  const http = new FakeHttp();
  await run(http, "", call("Write", {}));
  assert.equal(http.posts[0]!.session_id, "");
});

test("should write a 0600 mcp config pointing at node and the bridge entry when requested", () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-bridge-cfg-"));
  try {
    const layout = resolveHome({ OPEN_WORKD_HOME: home });
    ensureLayout(layout);
    const path = writeApproveMcpConfig(layout);
    assert.equal(path, approveMcpConfigPath(layout));
    assert.equal(statSync(path).mode & 0o777, 0o600);
    const server = JSON.parse(readFileSync(path, "utf8")).mcpServers.pilot;
    assert.equal(server.command, process.execPath);
    assert.ok(server.args[0].endsWith("approval-bridge/main.ts"));
    assert.equal(server.env.OPEN_WORKD_HOME, home);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("should reach the tunnel approvals path without any token when run as a real stdio process", async () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-bridge-e2e-"));
  const seen: { method?: string; url?: string; token?: string | string[] }[] = [];
  const server = createServer((request, response) => {
    seen.push({ method: request.method, url: request.url, token: request.headers["x-bridge-token"] });
    response.setHeader("content-type", "application/json");
    response.end(request.method === "POST" ? '{"id":9}' : '{"behavior":"allow","message":"ok"}');
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const layout = resolveHome({ OPEN_WORKD_HOME: home });
    ensureLayout(layout);
    writeTunnelPort(layout, (server.address() as AddressInfo).port);
    const config = JSON.parse(readFileSync(writeApproveMcpConfig(layout), "utf8")).mcpServers.pilot;
    const child = spawn(config.command, config.args, { env: { ...process.env, ...config.env, OGW_CC_SID: "s1" }, stdio: ["pipe", "pipe", "inherit"] });
    child.stdin.write(`${JSON.stringify(call("Write", {}))}\n`);
    child.stdin.end();
    let stdout = "";
    for await (const chunk of child.stdout) stdout += String(chunk);
    assert.equal(JSON.parse(JSON.parse(stdout).result.content[0].text).behavior, "allow");
    assert.equal(seen[0]!.url, "/approvals/api/internal/approvals");
    assert.equal(seen[1]!.url, "/approvals/api/internal/approvals/9/verdict?wait=105");
    assert.ok(seen.every((hit) => hit.token === undefined));
  } finally {
    server.close();
    rmSync(home, { recursive: true, force: true });
  }
});
