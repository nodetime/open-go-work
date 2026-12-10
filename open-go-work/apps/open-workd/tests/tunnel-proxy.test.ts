import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { request as httpRequest } from "node:http";
import { test } from "node:test";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { TunnelProxy, type TunnelTransport } from "../src/tunnel/proxy.ts";
import { clearTunnelPort, tunnelBaseUrl, writeTunnelPort } from "../src/tunnel/state.ts";

interface Call {
  method: string;
  params: Record<string, unknown>;
}

class FakeTransport implements TunnelTransport {
  calls: Call[] = [];
  notifications: Call[] = [];
  notify(method: string, params: unknown): void {
    this.notifications.push({ method, params: params as Record<string, unknown> });
  }
  /** Runs inside request() after the call is recorded; its return value is the response result. */
  onRequest: (call: Call) => Promise<unknown> = async () => ({ status: 200, headers: {} });
  async request(method: string, params: unknown): Promise<unknown> {
    const call = { method, params: params as Record<string, unknown> };
    this.calls.push(call);
    return this.onRequest(call);
  }
}

async function withProxy(body: (proxy: TunnelProxy, base: string, transport: FakeTransport) => Promise<void>, attach = true): Promise<void> {
  const proxy = new TunnelProxy();
  const transport = new FakeTransport();
  // Default behaviour: answer 200 and end the stream at once; tests override onRequest for streaming cases.
  transport.onRequest = async (call) => {
    queueMicrotask(() => proxy.handleEnd({ stream_id: call.params.stream_id }));
    return { status: 200, headers: {} };
  };
  if (attach) proxy.attach(transport);
  const port = await proxy.start();
  try {
    await body(proxy, `http://127.0.0.1:${port}`, transport);
  } finally {
    await proxy.stop();
  }
}

const chunkOf = (streamId: unknown, seq: number, text: string) => ({ stream_id: streamId, seq, data_base64: Buffer.from(text).toString("base64") });
const tick = (ms = 10): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

test("should return 404 when path matches no tunnel prefix", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const response = await fetch(`${base}/v1/messages`);
    assert.equal(response.status, 404);
    assert.equal(transport.calls.length, 0);
  });
});

test("should map /gateway/ prefix to the gateway target with the prefix stripped and query kept", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const response = await fetch(`${base}/gateway/v1/messages?beta=true`, {
      method: "POST",
      headers: { "content-type": "application/json", "anthropic-version": "2023-06-01" },
      body: '{"model":"m"}',
    });
    assert.equal(response.status, 200);
    const call = transport.calls[0]!;
    assert.equal(call.method, "tunnel.request");
    assert.equal(call.params.target, "gateway");
    assert.equal(call.params.path, "/v1/messages?beta=true");
    assert.equal(call.params.method, "POST");
    assert.equal(Buffer.from(String(call.params.body_base64), "base64").toString(), '{"model":"m"}');
    const headers = call.params.headers as Record<string, string>;
    assert.equal(headers["anthropic-version"], "2023-06-01");
    assert.equal(headers.host, undefined);
    assert.equal(headers["content-length"], undefined);
  });
});

test("should map /approvals/ prefix to the approvals target", async () => {
  await withProxy(async (_proxy, base, transport) => {
    await fetch(`${base}/approvals/api/internal/approvals/3/verdict`);
    assert.equal(transport.calls[0]!.params.target, "approvals");
    assert.equal(transport.calls[0]!.params.path, "/api/internal/approvals/3/verdict");
  });
});

test("should relay status and headers from the control plane result", async () => {
  await withProxy(async (proxy, base, transport) => {
    transport.onRequest = async (call) => {
      queueMicrotask(() => proxy.handleEnd({ stream_id: call.params.stream_id }));
      return { status: 429, headers: { "content-type": "application/json", "x-extra": "1" } };
    };
    const response = await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" });
    assert.equal(response.status, 429);
    assert.equal(response.headers.get("x-extra"), "1");
  });
});

test("should write chunks in order and end the body when tunnel.end arrives", async () => {
  await withProxy(async (proxy, base, transport) => {
    transport.onRequest = async (call) => {
      const id = call.params.stream_id;
      setTimeout(() => {
        proxy.handleChunk(chunkOf(id, 0, "data: 1\n\n"));
        proxy.handleChunk(chunkOf(id, 1, "data: 2\n\n"));
        setTimeout(() => {
          proxy.handleChunk(chunkOf(id, 2, "data: 3\n\n"));
          proxy.handleEnd({ stream_id: id });
        }, 20);
      }, 10);
      return { status: 200, headers: { "content-type": "text/event-stream" } };
    };
    const response = await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" });
    assert.equal(await response.text(), "data: 1\n\ndata: 2\n\ndata: 3\n\n");
  });
});

test("should not lose chunks when they arrive in the same tick as the response frame", async () => {
  await withProxy(async (proxy, base, transport) => {
    transport.onRequest = async (call) => {
      const id = call.params.stream_id;
      proxy.handleChunk(chunkOf(id, 0, "early"));
      proxy.handleEnd({ stream_id: id });
      return { status: 200, headers: {} };
    };
    const response = await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" });
    assert.equal(await response.text(), "early");
  });
});

test("should deliver the first chunk before the stream ends when upstream is still producing", async () => {
  await withProxy(async (proxy, base, transport) => {
    let streamId: unknown;
    transport.onRequest = async (call) => {
      streamId = call.params.stream_id;
      setTimeout(() => proxy.handleChunk(chunkOf(streamId, 0, "first")), 5);
      return { status: 200, headers: {} };
    };
    const response = await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" });
    const reader = response.body!.getReader();
    const first = await reader.read();
    assert.equal(Buffer.from(first.value!).toString(), "first");
    proxy.handleEnd({ stream_id: streamId });
    assert.equal((await reader.read()).done, true);
  });
});

test("should abort the response when tunnel.end carries an error", async () => {
  await withProxy(async (proxy, base, transport) => {
    transport.onRequest = async (call) => {
      const id = call.params.stream_id;
      setTimeout(() => {
        proxy.handleChunk(chunkOf(id, 0, "partial"));
        proxy.handleEnd({ stream_id: id, error: "upstream_error" });
      }, 10);
      return { status: 200, headers: {} };
    };
    // The abort may land before or after the headers reach the client; either way the read must fail.
    await assert.rejects(async () => (await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" })).text());
  });
});

test("should abort in-flight responses when the link is detached", async () => {
  await withProxy(async (proxy, base, transport) => {
    transport.onRequest = async (call) => {
      setTimeout(() => proxy.handleChunk(chunkOf(call.params.stream_id, 0, "partial")), 5);
      setTimeout(() => proxy.detach(), 30);
      return { status: 200, headers: {} };
    };
    await assert.rejects(async () => (await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}" })).text());
  });
});

test("should return 503 when no control link is attached", async () => {
  await withProxy(async (_proxy, base) => {
    const response = await fetch(`${base}/gateway/v1/models`);
    assert.equal(response.status, 503);
  }, false);
});

test("should return 502 when the control plane request fails", async () => {
  await withProxy(async (_proxy, base, transport) => {
    transport.onRequest = async () => {
      throw new Error("connection closed before a response arrived");
    };
    const response = await fetch(`${base}/gateway/v1/models`);
    assert.equal(response.status, 502);
  });
});

test("should ignore chunks for unknown streams without throwing", async () => {
  await withProxy(async (proxy) => {
    proxy.handleChunk(chunkOf("nope", 0, "x"));
    proxy.handleEnd({ stream_id: "nope" });
    proxy.handleChunk({ garbage: true });
    await tick();
  });
});

test("should listen on loopback only", async () => {
  const proxy = new TunnelProxy();
  const port = await proxy.start();
  try {
    const address = (proxy as unknown as { server: { address(): { address: string } } }).server.address();
    assert.equal(address.address, "127.0.0.1");
    assert.ok(port > 0);
  } finally {
    await proxy.stop();
  }
});

test("should expose the listen port through tunnelBaseUrl when the port was recorded", () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-tunnel-"));
  try {
    const layout = resolveHome({ OPEN_WORKD_HOME: home });
    ensureLayout(layout);
    assert.throws(() => tunnelBaseUrl(layout), /not listening/);
    writeTunnelPort(layout, 4321);
    assert.equal(tunnelBaseUrl(layout), "http://127.0.0.1:4321");
    clearTunnelPort(layout);
    assert.throws(() => tunnelBaseUrl(layout), /not listening/);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

async function untilTrue(condition: () => boolean, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("condition not met in time");
    await tick(10);
  }
}

test("should send tunnel.cancel when the client aborts mid-stream", async () => {
  await withProxy(async (proxy, base, transport) => {
    let streamId: unknown;
    transport.onRequest = async (call) => {
      streamId = call.params.stream_id;
      setTimeout(() => proxy.handleChunk(chunkOf(streamId, 0, "first")), 5);
      return { status: 200, headers: {} };
    };
    const controller = new AbortController();
    const response = await fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}", signal: controller.signal });
    await response.body!.getReader().read();
    controller.abort();
    await untilTrue(() => transport.notifications.length > 0);
    assert.deepEqual(transport.notifications, [{ method: "tunnel.cancel", params: { stream_id: streamId } }]);
  });
});

test("should send tunnel.cancel when the client aborts before the response head arrives", async () => {
  await withProxy(async (_proxy, base, transport) => {
    transport.onRequest = () => new Promise(() => undefined);
    const controller = new AbortController();
    const pending = fetch(`${base}/gateway/v1/messages`, { method: "POST", body: "{}", signal: controller.signal }).catch(() => undefined);
    await untilTrue(() => transport.calls.length > 0);
    controller.abort();
    await pending;
    await untilTrue(() => transport.notifications.length > 0);
    assert.equal(transport.notifications[0]!.method, "tunnel.cancel");
  });
});

test("should not send tunnel.cancel when the stream completed normally", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const response = await fetch(`${base}/gateway/v1/models`);
    await response.text();
    await tick(50);
    assert.deepEqual(transport.notifications, []);
  });
});

function rawRequest(port: number, headers: Record<string, string>): Promise<number> {
  return new Promise((resolve, reject) => {
    const request = httpRequest({ host: "127.0.0.1", port, path: "/gateway/v1/models", method: "GET", headers }, (response) => {
      response.resume();
      resolve(response.statusCode ?? 0);
    });
    request.on("error", reject);
    request.end();
  });
}

test("should return 403 when the request carries an Origin header", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const status = await rawRequest(Number(new URL(base).port), { origin: "https://evil.example" });
    assert.equal(status, 403);
    assert.equal(transport.calls.length, 0);
  });
});

test("should return 403 when Host is not the loopback listen address", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const port = Number(new URL(base).port);
    for (const host of [`evil.example:${port}`, `127.0.0.1:${port + 1}`, "127.0.0.1"]) {
      assert.equal(await rawRequest(port, { host }), 403, host);
    }
    assert.equal(transport.calls.length, 0);
  });
});

test("should return 403 when Sec-Fetch-Site marks a browser cross-site request", async () => {
  await withProxy(async (_proxy, base) => {
    assert.equal(await rawRequest(Number(new URL(base).port), { "sec-fetch-site": "cross-site" }), 403);
  });
});

test("should forward when Host is localhost with the listen port", async () => {
  await withProxy(async (_proxy, base, transport) => {
    const port = Number(new URL(base).port);
    assert.equal(await rawRequest(port, { host: `localhost:${port}` }), 200);
    assert.equal(transport.calls.length, 1);
  });
});
