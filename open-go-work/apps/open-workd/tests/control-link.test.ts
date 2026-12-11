import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";
import type { Assessment } from "@ogw/open-workd-protocol";
import { generateKeyPair, keyFilePath, loadIdentity, saveEnrollment, writePrivateKey } from "../src/identity/keys.ts";
import { ControlLink, type ControlLinkOptions } from "../src/link/control-link.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { StreamLog } from "../src/streams/stream-log.ts";
import { openDatabase } from "../src/store/db.ts";
import { getKv, listChannelCursors } from "../src/store/repos.ts";
import { FakeControlPlane, type Frame } from "./fake-control-plane.ts";

const NODE_ID = 7;
const ASSESSMENT: Assessment = { verdict: "ready", checked_at: "2026-12-10T00:00:00.000Z", items: [] };
const BLOCKED: Assessment = {
  verdict: "blocked",
  checked_at: "2026-12-10T00:00:00.000Z",
  items: [{ id: "docker", level: "hard", ok: false, detail: "not found" }],
};
const FAST = { heartbeatIntervalMs: 40, pingIntervalMs: 5000, handshakeTimeoutMs: 2000 };

interface Rig {
  plane: FakeControlPlane;
  server: string;
  home: string;
  layout: ReturnType<typeof resolveHome>;
  db: ReturnType<typeof openDatabase>;
  streams: StreamLog;
  assessCalls: number;
  logs: string[];
  link(overrides?: Partial<ControlLinkOptions>): ControlLink;
}

async function withRig(body: (rig: Rig) => Promise<void>, serverOverride?: string): Promise<void> {
  const home = mkdtempSync(join(tmpdir(), "open-workd-link-"));
  const layout = resolveHome({ OPEN_WORKD_HOME: home });
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  const streams = new StreamLog(db, layout.streamsDir);
  streams.recover();
  const plane = new FakeControlPlane();
  const server = await plane.start();
  const { privateKey, publicKeyBase64 } = generateKeyPair();
  plane.publicKeyBase64 = publicKeyBase64;
  writePrivateKey(layout, privateKey);
  saveEnrollment(db, { nodeId: NODE_ID, serverUrl: serverOverride ?? server, name: "box", publicKeyBase64, wsPath: "/api/open-workd/ws" });
  const rig: Rig = {
    plane,
    server,
    home,
    layout,
    db,
    streams,
    assessCalls: 0,
    logs: [],
    link: (overrides = {}) =>
      new ControlLink({
        identity: loadIdentity(layout, db)!,
        layout,
        db,
        streams,
        assess: async () => {
          rig.assessCalls += 1;
          return ASSESSMENT;
        },
        latestAssessment: () => ASSESSMENT,
        timing: FAST,
        log: (message) => rig.logs.push(message),
        ...overrides,
      }),
  };
  try {
    await body(rig);
  } finally {
    await plane.stop();
    streams.close();
    db.close();
    rmSync(home, { recursive: true, force: true });
  }
}

async function closedPortUrl(): Promise<string> {
  const probe = createServer();
  await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise<void>((resolve) => probe.close(() => resolve()));
  return `http://127.0.0.1:${port}`;
}

const isHello = (frame: Frame): boolean => frame.method === "node.hello";
const responsesTo = (plane: FakeControlPlane, id: string): Frame[] => plane.received.filter((frame) => frame.id === id && !frame.method);

async function until(condition: () => boolean, timeoutMs = 3000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("condition not met in time");
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

test("should complete the handshake with a verifiable signature and send hello with channel maxima", async () => {
  await withRig(async (rig) => {
    rig.streams.append("ch-a", "one");
    rig.streams.append("ch-a", "two");
    const link = rig.link();
    const done = link.run();
    const hello = await rig.plane.waitFor(isHello);
    assert.deepEqual(rig.plane.authResults, [true]);
    assert.equal(rig.plane.authFrames[0]!.node_id, NODE_ID);
    const params = hello.params as Frame;
    assert.equal(params.protocol_version, 2);
    assert.deepEqual(params.channels, [{ channel: "ch-a", max_seq: 2 }]);
    assert.deepEqual(params.assessment, ASSESSMENT);
    link.stop();
    assert.equal(await done, 0);
  });
});

test("should send heartbeat notifications when the link is established", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    const beat = await rig.plane.waitFor((frame) => frame.method === "node.heartbeat");
    assert.equal((beat.params as Frame).state, "running");
    const memory = (beat.params as Frame).memory as Frame;
    assert.ok(Number(memory.total_bytes) > 0, "heartbeat should carry total memory");
    assert.ok(Number(memory.available_bytes) <= Number(memory.total_bytes));
    assert.ok(Number(memory.process_rss_bytes) > 0);
    await until(() => rig.plane.received.filter((frame) => frame.method === "node.heartbeat").length >= 2);
    link.stop();
    await done;
  });
});

test("should exit 3 and not reconnect when the handshake is rejected", async () => {
  await withRig(async (rig) => {
    rig.plane.handshakeMode = "reject";
    const slept: number[] = [];
    const code = await rig.link({ sleep: async (ms) => void slept.push(ms) }).run();
    assert.equal(code, 3);
    assert.equal(rig.plane.connectionCount, 1);
    assert.deepEqual(slept, []);
  });
});

test("should double the reconnect delay up to the cap with jitter when the server is unreachable", async () => {
  // A just-closed port refuses connections immediately, so every attempt fails without a handshake.
  await withRig(async (rig) => {
    const delays: number[] = [];
    const link: ControlLink = rig.link({
      timing: { ...FAST, backoff: { baseMs: 100, capMs: 350, jitterRatio: 0.5, random: () => 0.5 } },
      sleep: async (ms) => {
        delays.push(ms);
        if (delays.length === 4) link.stop();
      },
    });
    assert.equal(await link.run(), 0);
    assert.deepEqual(delays, [125, 250, 438, 438]);
  }, await closedPortUrl());
});

test("should reconnect and say hello again when the connection drops after being established", async () => {
  await withRig(async (rig) => {
    const link = rig.link({ sleep: async () => undefined });
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.latest().terminate();
    await until(() => rig.plane.connectionCount === 2 && rig.plane.received.filter(isHello).length === 2);
    link.stop();
    await done;
    assert.deepEqual(rig.plane.authResults, [true, true]);
  });
});

test("should exit 4 and not reconnect when the server closes with the replaced code", async () => {
  await withRig(async (rig) => {
    const done = rig.link({ sleep: async () => undefined }).run();
    await rig.plane.waitFor(isHello);
    rig.plane.latest().close(4000);
    assert.equal(await done, 4);
    assert.equal(rig.plane.connectionCount, 1);
  });
});

test("should replay records after the given seq in order when stream.resume arrives", async () => {
  await withRig(async (rig) => {
    for (const data of ["a", "b", "c", "d"]) rig.streams.append("ch-a", data);
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("r1", "stream.resume", { channel: "ch-a", after_seq: 1 });
    await rig.plane.waitFor((frame) => frame.id === "r1");
    const outputs = rig.plane.received.filter((frame) => frame.method === "session.output").map((frame) => frame.params as Frame);
    assert.deepEqual(outputs.map((p) => [p.seq, p.data]), [[2, "b"], [3, "c"], [4, "d"]]);
    assert.deepEqual(responsesTo(rig.plane, "r1")[0]!.result, { replayed: 3 });
    link.stop();
    await done;
  });
});

test("should answer channel-not-found when stream.resume names an unknown channel", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("r1", "stream.resume", { channel: "nope", after_seq: 0 });
    const response = await rig.plane.waitFor((frame) => frame.id === "r1");
    assert.equal((response.error as Frame).code, -32004);
    link.stop();
    await done;
  });
});

test("should execute a request once and replay the recorded result when the same id arrives twice", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("dup-1", "node.assess");
    rig.plane.sendRequest("dup-1", "node.assess");
    await until(() => responsesTo(rig.plane, "dup-1").length === 2);
    rig.plane.sendRequest("dup-1", "node.assess");
    await until(() => responsesTo(rig.plane, "dup-1").length === 3);
    assert.equal(rig.assessCalls, 1);
    const results = responsesTo(rig.plane, "dup-1").map((frame) => JSON.stringify(frame.result));
    assert.equal(new Set(results).size, 1);
    link.stop();
    await done;
  });
});

test("should reply ok, exit 0 and not reconnect when gov.disconnect arrives", async () => {
  await withRig(async (rig) => {
    const done = rig.link({ sleep: async () => undefined }).run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("d1", "gov.disconnect", { reason: "maintenance" });
    assert.equal(await done, 0);
    assert.deepEqual(responsesTo(rig.plane, "d1")[0]!.result, { ok: true });
    await new Promise((resolve) => setTimeout(resolve, 100));
    assert.equal(rig.plane.connectionCount, 1);
    const audit = rig.db.prepare("SELECT action FROM audit_log WHERE action = 'gov.disconnect'").all();
    assert.equal(audit.length, 1);
  });
});

test("should delete identity, reply ok and exit 0 when gov.revoke arrives", async () => {
  await withRig(async (rig) => {
    const done = rig.link({ sleep: async () => undefined }).run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("v1", "gov.revoke");
    assert.equal(await done, 0);
    assert.deepEqual(responsesTo(rig.plane, "v1")[0]!.result, { ok: true });
    assert.equal(existsSync(keyFilePath(rig.layout)), false);
    assert.equal(getKv(rig.db, "node_id"), undefined);
    assert.equal(rig.plane.connectionCount, 1);
  });
});

test("should write config.json and merge later patches when gov.configure arrives", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("c1", "gov.configure", { max_concurrency: 3 });
    await rig.plane.waitFor((frame) => frame.id === "c1");
    rig.plane.sendRequest("c2", "gov.configure", { work_dirs: ["/srv/w"] });
    await rig.plane.waitFor((frame) => frame.id === "c2");
    assert.deepEqual(JSON.parse(readFileSync(rig.layout.configFile, "utf8")), { max_concurrency: 3, work_dirs: ["/srv/w"], work_dir: "/srv/w" });
    link.stop();
    await done;
  });
});

test("should record acked seq when stream.ack arrives", async () => {
  await withRig(async (rig) => {
    rig.streams.append("ch-a", "x");
    rig.streams.append("ch-a", "y");
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.latest().send(JSON.stringify({ jsonrpc: "2.0", method: "stream.ack", params: { channel: "ch-a", seq: 2 } }));
    await until(() => listChannelCursors(rig.db)[0]?.ackedSeq === 2);
    link.stop();
    await done;
  });
});

test("should answer method-not-found when the server sends an unknown request", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("x1", "nope.method");
    const response = await rig.plane.waitFor((frame) => frame.id === "x1");
    assert.equal((response.error as Frame).code, -32601);
    link.stop();
    await done;
  });
});

test("should exit 5 and not reconnect when hello is refused as version incompatible", async () => {
  await withRig(async (rig) => {
    rig.plane.helloError = { code: -32005, message: "protocol version 1 unsupported" };
    const slept: number[] = [];
    const code = await rig.link({ sleep: async (ms) => void slept.push(ms) }).run();
    assert.equal(code, 5);
    assert.equal(rig.plane.connectionCount, 1);
    assert.deepEqual(slept, []);
    assert.ok(rig.logs.some((line) => line.includes("protocol version 1 unsupported")));
  });
});

test("should persist work_dir from the first work_dirs entry when gov.configure arrives", async () => {
  await withRig(async (rig) => {
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("w1", "gov.configure", { work_dirs: ["/srv/a", "/srv/b"] });
    await rig.plane.waitFor((frame) => frame.id === "w1");
    assert.equal(JSON.parse(readFileSync(rig.layout.configFile, "utf8")).work_dir, "/srv/a");
    link.stop();
    await done;
  });
});

test("should execute once when the same id is retried on a new connection while the first handler still runs", async () => {
  await withRig(async (rig) => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const link = rig.link({
      sleep: async () => undefined,
      assess: async () => {
        rig.assessCalls += 1;
        await gate;
        return ASSESSMENT;
      },
    });
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("slow-1", "node.assess");
    await until(() => rig.assessCalls === 1);
    rig.plane.latest().terminate();
    await until(() => rig.plane.connectionCount === 2 && rig.plane.received.filter(isHello).length === 2);
    rig.plane.sendRequest("slow-1", "node.assess");
    await new Promise((resolve) => setTimeout(resolve, 50));
    release();
    await until(() => responsesTo(rig.plane, "slow-1").length === 1);
    assert.equal(rig.assessCalls, 1);
    link.stop();
    await done;
  });
});

test("should report waiting in heartbeats when the latest assessment is blocked", async () => {
  await withRig(async (rig) => {
    const link = rig.link({ latestAssessment: () => BLOCKED });
    const done = link.run();
    const beat = await rig.plane.waitFor((frame) => frame.method === "node.heartbeat");
    assert.equal((beat.params as Frame).state, "waiting");
    link.stop();
    await done;
  });
});

test("should refuse with invalid-request and not replay when a recorded id arrives with another method", async () => {
  await withRig(async (rig) => {
    rig.streams.append("ch-a", "x");
    const link = rig.link();
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("same-1", "node.assess");
    await until(() => responsesTo(rig.plane, "same-1").length === 1);
    rig.plane.sendRequest("same-1", "stream.resume", { channel: "ch-a", after_seq: 0 });
    await until(() => responsesTo(rig.plane, "same-1").length === 2);
    const second = responsesTo(rig.plane, "same-1")[1]!;
    assert.equal((second.error as Frame).code, -32600);
    assert.equal(second.result, undefined);
    link.stop();
    await done;
  });
});

test("should execute again when an id whose first attempt failed internally is retried", async () => {
  await withRig(async (rig) => {
    const link = rig.link({
      assess: async () => {
        rig.assessCalls += 1;
        if (rig.assessCalls === 1) throw new Error("probe crashed");
        return ASSESSMENT;
      },
    });
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.sendRequest("retry-1", "node.assess");
    await until(() => responsesTo(rig.plane, "retry-1").length === 1);
    assert.equal((responsesTo(rig.plane, "retry-1")[0]!.error as Frame).code, -32603);
    rig.plane.sendRequest("retry-1", "node.assess");
    await until(() => responsesTo(rig.plane, "retry-1").length === 2);
    assert.deepEqual(responsesTo(rig.plane, "retry-1")[1]!.result, ASSESSMENT);
    assert.equal(rig.assessCalls, 2);
    link.stop();
    await done;
  });
});

test("should drop the connection and reconnect when hello gets no answer within the handshake timeout", async () => {
  await withRig(async (rig) => {
    rig.plane.helloSilent = true;
    const link = rig.link({ sleep: async () => undefined, timing: { ...FAST, handshakeTimeoutMs: 150 } });
    const done = link.run();
    await until(() => rig.plane.connectionCount >= 2);
    assert.ok(rig.logs.includes("hello response timed out"));
    link.stop();
    assert.equal(await done, 0);
  });
});

test("should fail the pending hello when the connection closes before the answer", async () => {
  await withRig(async (rig) => {
    rig.plane.helloSilent = true;
    const link = rig.link({ sleep: async () => undefined });
    const done = link.run();
    await rig.plane.waitFor(isHello);
    rig.plane.latest().terminate();
    await until(() => rig.logs.some((line) => line.startsWith("hello failed: connection closed")));
    link.stop();
    await done;
  });
});
