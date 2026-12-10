import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { createHash, verify } from "node:crypto";
import { authPayload } from "@ogw/open-workd-protocol";
import { runEnrollCommand } from "../src/identity/enroll.ts";
import { runResetCommand, runStatusCommand } from "../src/identity/status.ts";
import { generateKeyPair, getPendingEnrollment, keyFilePath, publicKeyFingerprint, publicKeyFromBase64, signAuth, type PendingEnrollment } from "../src/identity/keys.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { getKv } from "../src/store/repos.ts";
import { fakeProbe } from "./doctor-fakes.ts";
import { FakeControlPlane } from "./fake-control-plane.ts";

const SECRET_TOKEN = "tok-super-secret-value";

async function withEnrollment<T>(body: (ctx: { home: string; server: string; plane: FakeControlPlane; out: string[]; err: string[] }) => Promise<T>): Promise<T> {
  const home = mkdtempSync(join(tmpdir(), "open-workd-id-"));
  const plane = new FakeControlPlane();
  const server = await plane.start();
  try {
    return await body({ home, server, plane, out: [], err: [] });
  } finally {
    await plane.stop();
    rmSync(home, { recursive: true, force: true });
  }
}

interface EnrollContext {
  home: string;
  server: string;
  out: string[];
  err: string[];
}

const OTHER_TOKEN = "tok-second-value";
const sha256Hex = (text: string): string => createHash("sha256").update(text).digest("hex");

function enroll(ctx: EnrollContext, probeOptions = {}, options: { fetchImpl?: typeof fetch; name?: string; token?: string } = {}): Promise<number> {
  return runEnrollCommand(["--server", ctx.server, "--token", options.token ?? SECRET_TOKEN, "--name", options.name ?? "box-1", "--work-dir", ctx.home], {
    probe: fakeProbe({ now: Date.now(), ...probeOptions }),
    env: { OPEN_WORKD_HOME: ctx.home },
    fetchImpl: options.fetchImpl,
    write: (text) => ctx.out.push(text),
    writeError: (text) => ctx.err.push(text),
  });
}

const isEnrollUrl = (input: string | URL | Request): boolean => String(input instanceof Request ? input.url : input).endsWith("/api/open-workd/enroll");

/** The enroll POST reaches the server (which commits) but the reply never comes back. */
const replyLost = (async (input: string | URL | Request, init?: RequestInit) => {
  const response = await fetch(input, init);
  if (isEnrollUrl(input)) throw new TypeError("socket hang up");
  return response;
}) as typeof fetch;

/** The enroll POST never reaches the server. */
const unreachable = (async (input: string | URL | Request, init?: RequestInit) => {
  if (isEnrollUrl(input)) throw new TypeError("connect ECONNREFUSED");
  return fetch(input, init);
}) as typeof fetch;

interface LocalIdentityState {
  keyExists: boolean;
  nodeId: string | undefined;
  pending: PendingEnrollment | undefined;
}

function localState(home: string): LocalIdentityState {
  const layout = resolveHome({ OPEN_WORKD_HOME: home });
  const db = openDatabase(layout.dbFile);
  try {
    return { keyExists: existsSync(keyFilePath(layout)), nodeId: getKv(db, "node_id"), pending: getPendingEnrollment(db) };
  } finally {
    db.close();
  }
}

test("should verify a signature with the published public key when signing the auth payload", () => {
  const { privateKey, publicKeyBase64 } = generateKeyPair();
  const signature = signAuth(privateKey, "nonce", 5, 1234);
  assert.equal(Buffer.from(publicKeyBase64, "base64").length, 32);
  assert.equal(verify(null, Buffer.from(authPayload("nonce", 5, 1234)), publicKeyFromBase64(publicKeyBase64), Buffer.from(signature, "base64")), true);
});

test("should send an owt_ prefixed token intact when enrolling", async () => {
  await withEnrollment(async (ctx) => {
    const token = "owt_-leading-dash-body_x";
    assert.equal(await enroll(ctx, {}, { token }), 0);
    assert.equal((ctx.plane.enrollRequests[0].body as { token?: string }).token, token);
  });
});

test("should send a dash-leading token intact when passed in the --token=value form", async () => {
  await withEnrollment(async (ctx) => {
    const token = "-abc";
    const code = await runEnrollCommand(["--server", ctx.server, `--token=${token}`, "--name", "box-1", "--work-dir", ctx.home], {
      probe: fakeProbe({ now: Date.now() }),
      env: { OPEN_WORKD_HOME: ctx.home },
      write: (text) => ctx.out.push(text),
      writeError: (text) => ctx.err.push(text),
    });
    assert.equal(code, 0);
    assert.equal((ctx.plane.enrollRequests[0].body as { token?: string }).token, token);
  });
});

test("should store identity in kv and a 0600 key file when enrollment succeeds", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx), 0);
    const layout = resolveHome({ OPEN_WORKD_HOME: ctx.home });
    assert.equal(statSync(keyFilePath(layout)).mode & 0o777, 0o600);
    const db = openDatabase(layout.dbFile);
    try {
      assert.equal(getKv(db, "node_id"), "7");
      assert.equal(getKv(db, "server_url"), ctx.server);
      assert.equal(getKv(db, "name"), "box-1");
      assert.equal(getKv(db, "public_key"), ctx.plane.publicKeyBase64);
      const dump = JSON.stringify(db.prepare("SELECT key, value FROM kv").all());
      assert.equal(dump.includes("PRIVATE KEY"), false);
      assert.equal(dump.includes(SECRET_TOKEN), false);
    } finally {
      db.close();
    }
    assert.equal(JSON.parse(readFileSync(layout.configFile, "utf8")).work_dir, ctx.home);
    assert.match(ctx.out.join(""), /node_id=7/);
    assert.equal(ctx.out.join("").includes(SECRET_TOKEN), false);
    assert.equal(ctx.err.join("").includes(SECRET_TOKEN), false);
  });
});

test("should exit 2 and send no request when the doctor verdict is blocked", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, { nodeVersion: "18.0.0" }), 2);
    assert.equal(ctx.plane.enrollRequests.length, 0);
    assert.match(ctx.err.join(""), /node_runtime|node/i);
    assert.equal(existsSync(keyFilePath(resolveHome({ OPEN_WORKD_HOME: ctx.home }))), false);
  });
});

test("should refuse and keep the existing identity when already enrolled", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx), 0);
    assert.equal(await enroll(ctx), 1);
    assert.match(ctx.err.join(""), /reset/);
    assert.equal(ctx.plane.enrollRequests.length, 1);
  });
});

test("should leave no key file and exit 3 when the token is rejected", async () => {
  await withEnrollment(async (ctx) => {
    ctx.plane.enrollBehavior = { status: 401, body: { detail: "bad token" } };
    assert.equal(await enroll(ctx), 3);
    assert.equal(existsSync(keyFilePath(resolveHome({ OPEN_WORKD_HOME: ctx.home }))), false);
    assert.equal(ctx.err.join("").includes(SECRET_TOKEN), false);
  });
});

test("should keep the server path prefix when posting the enrollment", async () => {
  await withEnrollment(async (ctx) => {
    const seen: string[] = [];
    const code = await runEnrollCommand(["--server", "http://cp.example/ogw/", "--token", SECRET_TOKEN, "--name", "n", "--work-dir", ctx.home], {
      probe: fakeProbe({ now: Date.now() }),
      env: { OPEN_WORKD_HOME: ctx.home },
      write: () => undefined,
      writeError: () => undefined,
      fetchImpl: (async (input: string | URL | Request) => {
        if (String(input).endsWith("/health")) return new Response("ok", { headers: { date: new Date().toUTCString() } });
        seen.push(String(input));
        return new Response(JSON.stringify({ node_id: 3, ws_path: "/api/open-workd/ws" }), { status: 200 });
      }) as typeof fetch,
    });
    assert.equal(code, 0);
    assert.ok(seen.includes("http://cp.example/ogw/api/open-workd/enroll"));
  });
});

test("should remove identity only when reset is confirmed with --yes", async () => {
  await withEnrollment(async (ctx) => {
    await enroll(ctx);
    const layout = resolveHome({ OPEN_WORKD_HOME: ctx.home });
    const deps = { env: { OPEN_WORKD_HOME: ctx.home }, write: () => undefined, writeError: () => undefined };
    assert.equal(runResetCommand([], deps), 1);
    assert.equal(existsSync(keyFilePath(layout)), true);
    assert.equal(runResetCommand(["--yes"], deps), 0);
    assert.equal(existsSync(keyFilePath(layout)), false);
    const db = openDatabase(layout.dbFile);
    try {
      assert.equal(getKv(db, "node_id"), undefined);
    } finally {
      db.close();
    }
  });
});

test("should print node id, assessment and exit 1 when status runs before enrollment", async () => {
  await withEnrollment(async (ctx) => {
    const deps = { env: { OPEN_WORKD_HOME: ctx.home }, write: (t: string) => void ctx.out.push(t), writeError: (t: string) => void ctx.err.push(t) };
    assert.equal(runStatusCommand([], deps), 1);
    await enroll(ctx);
    assert.equal(runStatusCommand([], deps), 0);
    assert.match(ctx.out.join(""), /node_id: 7[\s\S]*assessment: ready/);
  });
});

test("should send no request and create no key when the local config cannot be written", async () => {
  await withEnrollment(async (ctx) => {
    const layout = resolveHome({ OPEN_WORKD_HOME: ctx.home });
    ensureLayout(layout);
    mkdirSync(layout.configFile); // a directory where config.json belongs: the write fails
    assert.equal(await enroll(ctx), 3);
    assert.equal(ctx.plane.enrollRequests.length, 0);
    assert.deepEqual(localState(ctx.home), { keyExists: false, nodeId: undefined, pending: undefined });
  });
});

test("should keep the key and pending enrollment when the server accepted but the reply was lost", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: replyLost }), 3);
    assert.equal(ctx.plane.enrollRequests.length, 1);
    assert.deepEqual(localState(ctx.home), {
      keyExists: true,
      nodeId: undefined,
      pending: { server_url: ctx.server, name: "box-1", public_key: ctx.plane.publicKeyBase64, token_sha256: sha256Hex(SECRET_TOKEN) },
    });
    assert.match(ctx.err.join(""), /outcome unknown[\s\S]*kept/);
    assert.equal(ctx.err.join("").includes(SECRET_TOKEN), false);
  });
});

test("should keep the key and pending enrollment when saving an accepted enrollment fails locally", async () => {
  await withEnrollment(async (ctx) => {
    const layout = resolveHome({ OPEN_WORKD_HOME: ctx.home });
    ensureLayout(layout);
    const db = openDatabase(layout.dbFile);
    // Fails on the last identity row, so a non-atomic save would leave node_id behind.
    db.exec("CREATE TRIGGER fail_ws_path BEFORE INSERT ON kv WHEN NEW.key = 'ws_path' BEGIN SELECT RAISE(ABORT, 'disk full'); END");
    db.close();
    assert.equal(await enroll(ctx), 3);
    const state = localState(ctx.home);
    assert.deepEqual(
      { keyExists: state.keyExists, nodeId: state.nodeId, pendingKey: state.pending?.public_key },
      { keyExists: true, nodeId: undefined, pendingKey: ctx.plane.publicKeyBase64 },
    );
    assert.match(ctx.err.join(""), /accepted node_id=7/);
  });
});

for (const status of [401, 409, 422]) {
  test(`should delete the temporary key and pending enrollment when the server answers ${status}`, async () => {
    await withEnrollment(async (ctx) => {
      ctx.plane.enrollBehavior = { status, body: { detail: "refused" } };
      assert.equal(await enroll(ctx), 3);
      assert.deepEqual(localState(ctx.home), { keyExists: false, nodeId: undefined, pending: undefined });
    });
  });
}

test("should present the same public key when retrying after an unknown outcome", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: unreachable }), 3);
    const firstKey = localState(ctx.home).pending?.public_key;
    assert.equal(await enroll(ctx), 0);
    assert.deepEqual(
      { sent: ctx.plane.enrollRequests.map((request) => request.body.public_key), state: localState(ctx.home) },
      { sent: [firstKey], state: { keyExists: true, nodeId: "7", pending: undefined } },
    );
  });
});

test("should keep the key and point to an admin when a retried enrollment is answered 401", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: replyLost }), 3);
    ctx.plane.enrollBehavior = { status: 401, body: { detail: "token used" } };
    assert.equal(await enroll(ctx), 3);
    const state = localState(ctx.home);
    assert.deepEqual({ keyExists: state.keyExists, pendingKey: state.pending?.public_key }, { keyExists: true, pendingKey: ctx.plane.publicKeyBase64 });
    assert.match(ctx.err.join(""), /admin[\s\S]*node list/);
  });
});

test("should refuse a different name while an earlier enrollment is unresolved", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: unreachable }), 3);
    assert.equal(await enroll(ctx, {}, { name: "box-2" }), 1);
    assert.equal(ctx.plane.enrollRequests.length, 0);
    assert.match(ctx.err.join(""), /unresolved enrollment for name "box-1"/);
  });
});

test("should keep the key when a resumed enrollment with a different token is answered 409", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: replyLost }), 3);
    ctx.plane.enrollBehavior = { status: 409, body: { detail: "name taken" } };
    assert.equal(await enroll(ctx, {}, { token: OTHER_TOKEN }), 3);
    const state = localState(ctx.home);
    assert.deepEqual({ keyExists: state.keyExists, pendingKey: state.pending?.public_key }, { keyExists: true, pendingKey: ctx.plane.publicKeyBase64 });
    assert.match(ctx.err.join(""), /admin[\s\S]*node list/);
  });
});

test("should clean up when a resumed enrollment with the same token is answered 409", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: unreachable }), 3);
    ctx.plane.enrollBehavior = { status: 409, body: { detail: "name taken" } };
    assert.equal(await enroll(ctx), 3);
    assert.deepEqual(localState(ctx.home), { keyExists: false, nodeId: undefined, pending: undefined });
  });
});

test("should show the pending enrollment when status runs before an unresolved enrollment finishes", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: unreachable }), 3);
    const pendingKey = localState(ctx.home).pending?.public_key ?? "";
    const out: string[] = [];
    const deps = { env: { OPEN_WORKD_HOME: ctx.home }, write: (t: string) => void out.push(t), writeError: (t: string) => void out.push(t) };
    assert.equal(runStatusCommand([], deps), 1);
    assert.match(out.join(""), new RegExp(`pending enrollment: server=${ctx.server} name=box-1 public_key=${publicKeyFingerprint(pendingKey)}`));
  });
});

test("should tell the operator to have an admin check the node list when reset discards a pending enrollment", async () => {
  await withEnrollment(async (ctx) => {
    assert.equal(await enroll(ctx, {}, { fetchImpl: replyLost }), 3);
    const out: string[] = [];
    assert.equal(runResetCommand(["--yes"], { env: { OPEN_WORKD_HOME: ctx.home }, write: (t) => void out.push(t), writeError: (t) => void out.push(t) }), 0);
    assert.match(out.join(""), /pending enrollment[\s\S]*admin[\s\S]*node list/);
    assert.deepEqual(localState(ctx.home), { keyExists: false, nodeId: undefined, pending: undefined });
  });
});
