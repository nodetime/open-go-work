import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, renameSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { PACK_MAX_BYTES } from "@ogw/open-workd-protocol";
import { handleRequest, RpcError, type HandlerContext } from "../src/link/handlers.ts";
import { packDigest, type PackFile } from "../src/packs/digest.ts";
import { installPack, packDir, packsManifest, PackRejectedError, type PacksPutParams } from "../src/packs/store.ts";
import { ensureLayout, resolveHome, type NodeLayout } from "../src/paths.ts";

// Shared with apps/server/tests/unit/test_open_workd_packs.py (same three files, unordered).
const GOLDEN_DIGEST = "13ceeeeb5d71ab4f14d965355b63d3157084a818a4b0c53b4758098b257c4bc0";

function goldenFiles(): PackFile[] {
  return [
    { path: "b/two.txt", mode: 0o644, data: Buffer.from("two") },
    { path: "a.sh", mode: 0o755, data: Buffer.from("echo hi\n") },
    { path: "empty", mode: 0o600, data: Buffer.alloc(0) },
  ];
}

function putParams(name: string, files: PackFile[], sha256 = packDigest(files)): PacksPutParams {
  return { name, sha256, files: files.map((f) => ({ path: f.path, mode: f.mode, data_base64: f.data.toString("base64") })) };
}

function withLayout(body: (layout: NodeLayout) => void | Promise<void>): Promise<void> | void {
  const home = mkdtempSync(join(tmpdir(), "open-workd-packs-"));
  const layout = resolveHome({ OPEN_WORKD_HOME: home });
  ensureLayout(layout);
  const finish = (): void => rmSync(home, { recursive: true, force: true });
  try {
    const result = body(layout);
    if (result) return result.finally(finish);
  } catch (error) {
    finish();
    throw error;
  }
  finish();
}

test("should match the control plane golden hash when files are given unordered", () => {
  assert.equal(packDigest(goldenFiles()), GOLDEN_DIGEST);
});

test("should install files with exact modes and report the same hash when put succeeds", () =>
  withLayout((layout) => {
    installPack(layout, putParams("platform", goldenFiles()));
    assert.equal(statSync(join(packDir(layout, "platform"), "a.sh")).mode & 0o777, 0o755);
    assert.equal(readFileSync(join(packDir(layout, "platform"), "b/two.txt"), "utf8"), "two");
    assert.deepEqual(packsManifest(layout), [{ name: "platform", sha256: GOLDEN_DIGEST }]);
  }));

test("should replace the previous version and leave no temp dirs when a pack is put again", () =>
  withLayout((layout) => {
    installPack(layout, putParams("platform", goldenFiles()));
    const next = [{ path: "only.txt", mode: 0o644, data: Buffer.from("new") }];
    installPack(layout, putParams("platform", next));
    assert.equal(existsSync(join(packDir(layout, "platform"), "a.sh")), false);
    assert.equal(packsManifest(layout)[0]!.sha256, packDigest(next));
    assert.equal(existsSync(`${packDir(layout, "platform")}.tmp`), false);
    assert.equal(existsSync(`${packDir(layout, "platform")}.old`), false);
  }));

test("should keep the old version untouched when the new content fails verification", () =>
  withLayout((layout) => {
    installPack(layout, putParams("platform", goldenFiles()));
    const bad = putParams("platform", [{ path: "x", mode: 0o644, data: Buffer.from("x") }], "0".repeat(64));
    assert.throws(() => installPack(layout, bad), PackRejectedError);
    assert.equal(packsManifest(layout)[0]!.sha256, GOLDEN_DIGEST);
    assert.equal(existsSync(`${packDir(layout, "platform")}.tmp`), false);
  }));

test("should restore the previous version when a swap was interrupted before the final rename", () =>
  withLayout((layout) => {
    installPack(layout, putParams("platform", goldenFiles()));
    // Simulate the crash window: final moved aside, new one not yet in place.
    const dir = packDir(layout, "platform");
    renameSync(dir, `${dir}.old`);
    assert.deepEqual(packsManifest(layout), [{ name: "platform", sha256: GOLDEN_DIGEST }]);
  }));

test("should refuse the pack when it exceeds the size limit", () =>
  withLayout((layout) => {
    const huge = putParams("platform", [], packDigest([]));
    huge.files = [{ path: "big", mode: 0o644, data_base64: Buffer.alloc(PACK_MAX_BYTES + 1).toString("base64") }];
    assert.throws(() => installPack(layout, huge), /exceeds/);
    assert.equal(existsSync(packDir(layout, "platform")), false);
  }));

test("should refuse the pack when a path escapes the pack directory", () =>
  withLayout((layout) => {
    const files = [{ path: "../evil", mode: 0o644, data: Buffer.from("x") }];
    assert.throws(() => installPack(layout, putParams("platform", files)), PackRejectedError);
  }));

test("should refuse the pack when the name is not a plain directory name", () =>
  withLayout((layout) => {
    assert.throws(() => installPack(layout, putParams("../x", goldenFiles())), PackRejectedError);
  }));

test("should answer packs.put and packs.manifest over the handler table when requested", () =>
  withLayout(async (layout) => {
    const context = { layout } as HandlerContext;
    const put = await handleRequest(context, "packs.put", putParams("platform", goldenFiles()));
    assert.deepEqual(put.result, { ok: true });
    const manifest = await handleRequest(context, "packs.manifest", {});
    assert.deepEqual(manifest.result, { packs: [{ name: "platform", sha256: GOLDEN_DIGEST }] });
  }));

test("should map a rejected pack to invalid params when packs.put is refused", () =>
  withLayout(async (layout) => {
    const params = putParams("platform", goldenFiles(), "f".repeat(64));
    await assert.rejects(handleRequest({ layout } as HandlerContext, "packs.put", params), (error: unknown) => error instanceof RpcError && error.code === -32602);
  }));
