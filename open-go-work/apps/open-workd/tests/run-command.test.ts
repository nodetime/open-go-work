import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { generateKeyPair, saveEnrollment, writePrivateKey } from "../src/identity/keys.ts";
import { mergeConfig } from "../src/link/node-config.ts";
import { runRunCommand } from "../src/link/run-command.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { FakeControlPlane, type Frame } from "./fake-control-plane.ts";

test("should assess the persisted work_dir when node.assess arrives regardless of cwd", async () => {
  const home = mkdtempSync(join(tmpdir(), "open-workd-run-"));
  const workDir = mkdtempSync(join(tmpdir(), "open-workd-run-wd-"));
  const plane = new FakeControlPlane();
  const server = await plane.start();
  try {
    const layout = resolveHome({ OPEN_WORKD_HOME: home });
    ensureLayout(layout);
    const { privateKey, publicKeyBase64 } = generateKeyPair();
    plane.publicKeyBase64 = publicKeyBase64;
    writePrivateKey(layout, privateKey);
    const db = openDatabase(layout.dbFile);
    saveEnrollment(db, { nodeId: 7, serverUrl: server, name: "box", publicKeyBase64, wsPath: "/api/open-workd/ws" });
    db.close();
    mergeConfig(layout, { work_dir: workDir });

    let stop!: () => void;
    const done = runRunCommand([], { env: { OPEN_WORKD_HOME: home }, log: () => undefined, onReady: (fn) => void (stop = fn) });
    await plane.waitFor((frame) => frame.method === "node.hello");
    plane.sendRequest("a1", "node.assess");
    const response = await plane.waitFor((frame) => frame.id === "a1" && !frame.method);
    const items = (response.result as Frame).items as { id: string; detail: string }[];
    assert.ok(items.find((item) => item.id === "work_dir")!.detail.includes(workDir));
    stop();
    assert.equal(await done, 0);
  } finally {
    await plane.stop();
    rmSync(home, { recursive: true, force: true });
    rmSync(workDir, { recursive: true, force: true });
  }
});
