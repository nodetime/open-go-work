import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { verify } from "node:crypto";
import { authPayload } from "@ogw/open-workd-protocol";
import { runEnrollCommand } from "../src/identity/enroll.ts";
import { runResetCommand, runStatusCommand } from "../src/identity/status.ts";
import { generateKeyPair, keyFilePath, publicKeyFromBase64, signAuth } from "../src/identity/keys.ts";
import { resolveHome } from "../src/paths.ts";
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

function enroll(ctx: { home: string; server: string; out: string[]; err: string[] }, probeOptions = {}): Promise<number> {
  return runEnrollCommand(["--server", ctx.server, "--token", SECRET_TOKEN, "--name", "box-1", "--work-dir", ctx.home], {
    probe: fakeProbe({ now: Date.now(), ...probeOptions }),
    env: { OPEN_WORKD_HOME: ctx.home },
    write: (text) => ctx.out.push(text),
    writeError: (text) => ctx.err.push(text),
  });
}

test("should verify a signature with the published public key when signing the auth payload", () => {
  const { privateKey, publicKeyBase64 } = generateKeyPair();
  const signature = signAuth(privateKey, "nonce", 5, 1234);
  assert.equal(Buffer.from(publicKeyBase64, "base64").length, 32);
  assert.equal(verify(null, Buffer.from(authPayload("nonce", 5, 1234)), publicKeyFromBase64(publicKeyBase64), Buffer.from(signature, "base64")), true);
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
