import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import type { Assessment } from "@ogw/open-workd-protocol";
import { ExecHost } from "../src/exec/host.ts";
import { runEnrollCommand } from "../src/identity/enroll.ts";
import { generateKeyPair, loadIdentity, saveEnrollment, writePrivateKey } from "../src/identity/keys.ts";
import { ControlLink } from "../src/link/control-link.ts";
import { mergeConfig } from "../src/link/node-config.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { StreamLog } from "../src/streams/stream-log.ts";
import { fakeProbe } from "./doctor-fakes.ts";
import { FakeControlPlane, type Frame } from "./fake-control-plane.ts";
import { FAKE_CLAUDE } from "./exec-rig.ts";

const ASSESSMENT: Assessment = { verdict: "ready", checked_at: "2026-12-10T00:00:00.000Z", items: [] };
const FAST = { heartbeatIntervalMs: 40, pingIntervalMs: 5000, handshakeTimeoutMs: 2000 };
const isHeartbeat = (frame: Frame): boolean => frame.method === "node.heartbeat";

async function withExecLink(body: (rig: { plane: FakeControlPlane; work: string }) => Promise<void>): Promise<void> {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "open-workd-exec-link-")));
  const work = join(root, "work");
  mkdirSync(work);
  const layout = resolveHome({ OPEN_WORKD_HOME: join(root, "home") });
  ensureLayout(layout);
  mergeConfig(layout, { work_dir: work, claude_command: FAKE_CLAUDE });
  const db = openDatabase(layout.dbFile);
  const streams = new StreamLog(db, layout.streamsDir);
  streams.recover();
  const plane = new FakeControlPlane();
  const server = await plane.start();
  const { privateKey, publicKeyBase64 } = generateKeyPair();
  plane.publicKeyBase64 = publicKeyBase64;
  writePrivateKey(layout, privateKey);
  saveEnrollment(db, { nodeId: 7, serverUrl: server, name: "box", publicKeyBase64, wsPath: "/api/open-workd/ws" });
  const exec = new ExecHost({ layout, streams });
  const link = new ControlLink({
    identity: loadIdentity(layout, db)!,
    layout,
    db,
    streams,
    exec,
    assess: async () => ASSESSMENT,
    latestAssessment: () => ASSESSMENT,
    timing: { ...FAST, backoff: { baseMs: 50, capMs: 50, jitterRatio: 0 } },
  });
  const done = link.run();
  try {
    await plane.waitFor(isHeartbeat);
    await body({ plane, work });
  } finally {
    link.stop();
    await done;
    await exec.shutdown();
    await plane.stop();
    streams.close();
    db.close();
    rmSync(root, { recursive: true, force: true });
  }
}

test("should report work_dirs in node.hello when config has only the enroll work_dir", async () => {
  await withExecLink(async ({ plane, work }) => {
    const hello = await plane.waitFor((frame) => frame.method === "node.hello");
    assert.deepEqual((hello.params as Frame).work_dirs, [work]);
  });
});

test("should distinguish running sessions from historical logs when reconnecting", async () => {
  await withExecLink(async ({ plane, work }) => {
    for (const channel of ["finished", "running"]) {
      plane.sendRequest(channel, "session.start", { channel, cwd: work, claude_args: ["-p"], env: {}, model_source: "subscription" });
      await plane.waitFor((frame) => frame.method === "session.output" && (frame.params as Frame).channel === channel);
    }
    plane.latest().send(JSON.stringify({ jsonrpc: "2.0", method: "session.close_stdin", params: { channel: "finished" } }));
    await plane.waitFor((frame) => frame.method === "session.exit");
    const first = await plane.waitFor((frame) => frame.method === "node.hello");
    plane.latest().terminate();
    const hello = await plane.waitFor((frame) => frame !== first && frame.method === "node.hello");
    assert.deepEqual((hello.params as Frame).session_inventory, { running: ["running"], pending_exit: [] });
  });
});

test("should run a session over the link and stream output then exit when session.start is requested", async () => {
  await withExecLink(async ({ plane, work }) => {
    plane.sendRequest("r1", "session.start", { channel: "c1", cwd: work, claude_args: ["-p"], env: {}, model_source: "subscription" });
    const reply = await plane.waitFor((frame) => frame.id === "r1");
    assert.ok(Number((reply.result as Frame).pid) > 0);
    const output = await plane.waitFor((frame) => frame.method === "session.output");
    assert.equal((output.params as Frame).channel, "c1");
    assert.equal((output.params as Frame).seq, 1);
    plane.latest().send(JSON.stringify({ jsonrpc: "2.0", method: "session.close_stdin", params: { channel: "c1" } }));
    const exit = await plane.waitFor((frame) => frame.method === "session.exit");
    assert.equal((exit.params as Frame).code, 0);
  });
});

test("should answer fs.list over the link and reject an outside path with -32002", async () => {
  await withExecLink(async ({ plane, work }) => {
    plane.sendRequest("f1", "fs.list", { path: work });
    assert.deepEqual(((await plane.waitFor((frame) => frame.id === "f1")).result as Frame).entries, []);
    plane.sendRequest("f2", "fs.list", { path: tmpdir() });
    const refused = await plane.waitFor((frame) => frame.id === "f2");
    assert.equal((refused.error as Frame).code, -32002);
  });
});

test("should answer invalid params when git.run uses a forbidden subcommand over the link", async () => {
  await withExecLink(async ({ plane, work }) => {
    plane.sendRequest("g1", "git.run", { cwd: work, args: ["config", "user.name", "x"] });
    const refused = await plane.waitFor((frame) => frame.id === "g1");
    assert.equal((refused.error as Frame).code, -32602);
  });
});

test("should send the label in the enroll request when --label is given", async () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-label-"));
  const plane = new FakeControlPlane();
  const server = await plane.start();
  try {
    const code = await runEnrollCommand(["--server", server, "--token", "t", "--name", "box", "--work-dir", home, "--label", "remote"], {
      probe: fakeProbe({ now: Date.now() }),
      env: { OPEN_WORKD_HOME: home },
      write: () => undefined,
      writeError: () => undefined,
    });
    assert.equal(code, 0);
    assert.equal(plane.enrollRequests[0]?.body.label, "remote");
  } finally {
    await plane.stop();
    rmSync(home, { recursive: true, force: true });
  }
});

test("should refuse an unknown label when enrolling", async () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-label-"));
  const errors: string[] = [];
  try {
    const code = await runEnrollCommand(["--server", "http://127.0.0.1:1", "--token", "t", "--name", "box", "--label", "cloud"], {
      probe: fakeProbe({ now: Date.now() }),
      env: { OPEN_WORKD_HOME: home },
      write: () => undefined,
      writeError: (text) => errors.push(text),
    });
    assert.equal(code, 1);
    assert.match(errors.join(""), /--label must be one of: local, remote/);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("should omit the label from the enroll request when --label is not given", async () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-label-"));
  const plane = new FakeControlPlane();
  const server = await plane.start();
  try {
    await runEnrollCommand(["--server", server, "--token", "t", "--name", "box", "--work-dir", home], {
      probe: fakeProbe({ now: Date.now() }),
      env: { OPEN_WORKD_HOME: home },
      write: () => undefined,
      writeError: () => undefined,
    });
    assert.ok(!("label" in (plane.enrollRequests[0]?.body ?? {})));
  } finally {
    await plane.stop();
    rmSync(home, { recursive: true, force: true });
  }
});
