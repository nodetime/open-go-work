import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import type { Assessment } from "@ogw/open-workd-protocol";
import { generateKeyPair, loadIdentity, saveEnrollment, writePrivateKey } from "../src/identity/keys.ts";
import { ControlLink } from "../src/link/control-link.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { StreamLog } from "../src/streams/stream-log.ts";
import { openDatabase } from "../src/store/db.ts";
import { TunnelProxy } from "../src/tunnel/proxy.ts";
import { FakeControlPlane, type Frame } from "./fake-control-plane.ts";

const NODE_ID = 7;
const ASSESSMENT: Assessment = { verdict: "ready", checked_at: "2026-12-10T00:00:00.000Z", items: [] };
const FAST = { heartbeatIntervalMs: 40, pingIntervalMs: 5000, handshakeTimeoutMs: 2000 };
const isHeartbeat = (frame: Frame): boolean => frame.method === "node.heartbeat";
const isTunnelRequest = (frame: Frame): boolean => frame.method === "tunnel.request";
const b64 = (text: string): string => Buffer.from(text).toString("base64");

async function withTunnelLink(body: (rig: { plane: FakeControlPlane; base: string; link: ControlLink; done: Promise<number> }) => Promise<void>): Promise<void> {
  const home = mkdtempSync(join(tmpdir(), "open-workd-tunnel-link-"));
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
  saveEnrollment(db, { nodeId: NODE_ID, serverUrl: server, name: "box", publicKeyBase64, wsPath: "/api/open-workd/ws" });
  const tunnel = new TunnelProxy();
  const port = await tunnel.start();
  const link = new ControlLink({
    identity: loadIdentity(layout, db)!,
    layout,
    db,
    streams,
    assess: async () => ASSESSMENT,
    latestAssessment: () => ASSESSMENT,
    timing: { ...FAST, backoff: { baseMs: 60_000, capMs: 60_000, jitterRatio: 0 } },
    tunnel,
  });
  const done = link.run();
  try {
    // The first heartbeat is sent right after hello succeeded, which is when the tunnel gets attached.
    await plane.waitFor(isHeartbeat);
    await body({ plane, base: `http://127.0.0.1:${port}`, link, done });
  } finally {
    link.stop();
    await done;
    await tunnel.stop();
    await plane.stop();
    streams.close();
    db.close();
    rmSync(home, { recursive: true, force: true });
  }
}

test("should carry a request over the link and stream the response back in order", async () => {
  await withTunnelLink(async ({ plane, base }) => {
    const pending = fetch(`${base}/gateway/v1/messages`, { method: "POST", body: '{"a":1}', headers: { "x-api-key": "node-side-placeholder" } });
    const request = await plane.waitFor(isTunnelRequest);
    const params = request.params as Frame;
    assert.equal(params.target, "gateway");
    assert.equal(params.path, "/v1/messages");
    assert.equal(Buffer.from(String(params.body_base64), "base64").toString(), '{"a":1}');
    const socket = plane.latest();
    socket.send(JSON.stringify({ jsonrpc: "2.0", id: request.id, result: { status: 200, headers: { "content-type": "text/event-stream" } } }));
    for (const [seq, text] of ["one", "two", "three"].entries()) {
      socket.send(JSON.stringify({ jsonrpc: "2.0", method: "tunnel.chunk", params: { stream_id: params.stream_id, seq, data_base64: b64(text) } }));
    }
    socket.send(JSON.stringify({ jsonrpc: "2.0", method: "tunnel.end", params: { stream_id: params.stream_id } }));
    const response = await pending;
    assert.equal(response.status, 200);
    assert.equal(await response.text(), "onetwothree");
  });
});

test("should return 502 when the control plane answers the request with an error", async () => {
  await withTunnelLink(async ({ plane, base }) => {
    const pending = fetch(`${base}/approvals/api/internal/approvals`, { method: "POST", body: "{}" });
    const request = await plane.waitFor(isTunnelRequest);
    plane.latest().send(JSON.stringify({ jsonrpc: "2.0", id: request.id, error: { code: -32603, message: "tunnel internal error" } }));
    assert.equal((await pending).status, 502);
  });
});

test("should abort the in-flight response when the websocket drops mid-stream", async () => {
  await withTunnelLink(async ({ plane, base }) => {
    const pending = fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" });
    const request = await plane.waitFor(isTunnelRequest);
    const params = request.params as Frame;
    const socket = plane.latest();
    socket.send(JSON.stringify({ jsonrpc: "2.0", id: request.id, result: { status: 200, headers: {} } }));
    socket.send(JSON.stringify({ jsonrpc: "2.0", method: "tunnel.chunk", params: { stream_id: params.stream_id, seq: 0, data_base64: b64("partial") } }));
    const response = await pending;
    const reader = response.body!.getReader();
    await reader.read();
    socket.terminate();
    await assert.rejects(async () => {
      for (;;) if ((await reader.read()).done) return;
    });
  });
});

test("should answer 503 immediately when the link is down and nothing is attached", async () => {
  await withTunnelLink(async ({ plane, base }) => {
    plane.latest().terminate();
    const deadline = Date.now() + 3000;
    let status = 0;
    while (status !== 503 && Date.now() < deadline) {
      status = (await fetch(`${base}/gateway/v1/models`)).status;
      if (status !== 503) await new Promise((resolve) => setTimeout(resolve, 20));
    }
    assert.equal(status, 503);
  });
});

test("should send a tunnel.cancel notification over the link when the client aborts", async () => {
  await withTunnelLink(async ({ plane, base }) => {
    const controller = new AbortController();
    const pending = fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}", signal: controller.signal });
    const request = await plane.waitFor(isTunnelRequest);
    const params = request.params as Frame;
    const socket = plane.latest();
    socket.send(JSON.stringify({ jsonrpc: "2.0", id: request.id, result: { status: 200, headers: {} } }));
    socket.send(JSON.stringify({ jsonrpc: "2.0", method: "tunnel.chunk", params: { stream_id: params.stream_id, seq: 0, data_base64: b64("x") } }));
    const response = await pending;
    await response.body!.getReader().read();
    controller.abort();
    const cancel = await plane.waitFor((frame) => frame.method === "tunnel.cancel");
    assert.deepEqual(cancel.params, { stream_id: params.stream_id });
  });
});
