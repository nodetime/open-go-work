import assert from "node:assert/strict";
import { existsSync, lstatSync, mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { ERROR_CODES, FS_READ_MAX_BYTES } from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../src/link/rpc-error.ts";
import { withExecRig, type ExecRig } from "./exec-rig.ts";

const b64 = (text: string): string => Buffer.from(text).toString("base64");
const outOfBounds = (error: unknown): boolean => error instanceof RpcError && error.code === ERROR_CODES.pathOutOfBounds;
const invalidParams = (error: unknown): boolean => error instanceof RpcError && error.code === JSONRPC_INVALID_PARAMS;
const call = (rig: ExecRig, method: string, params: unknown): Promise<unknown> => rig.host.request(method, params);

test("should list entries with kind and size when path is inside the work dir", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "hello");
    mkdirSync(join(rig.work, "sub"));
    const result = (await call(rig, "fs.list", { path: rig.work })) as { entries: { name: string; kind: string; size: number }[] };
    assert.deepEqual(result.entries.map((entry) => [entry.name, entry.kind]), [["a.txt", "file"], ["sub", "dir"]]);
    assert.equal(result.entries[0]?.size, 5);
  });
});

test("should descend only to the requested depth when fs.list gets a depth", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(join(rig.work, "a", "b", "c"), { recursive: true });
    const shallow = (await call(rig, "fs.list", { path: rig.work })) as { entries: unknown[] };
    const deep = (await call(rig, "fs.list", { path: rig.work, depth: 2 })) as { entries: { name: string }[] };
    assert.equal(shallow.entries.length, 1);
    assert.deepEqual(deep.entries.map((entry) => entry.name), ["a", "b"]);
  });
});

test("should report a symlink as a link and not descend into it when listing", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "secret.txt"), "x");
    symlinkSync(rig.outside, join(rig.work, "link"));
    const result = (await call(rig, "fs.list", { path: rig.work, depth: 3 })) as { entries: { name: string; kind: string }[] };
    assert.deepEqual(result.entries.map((entry) => [entry.name, entry.kind]), [["link", "symlink"]]);
  });
});

test("should stat a file when path is inside the work dir", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "hello");
    const entry = (await call(rig, "fs.stat", { path: join(rig.work, "a.txt") })) as { kind: string; size: number; name: string };
    assert.deepEqual([entry.kind, entry.size, entry.name], ["file", 5, "a.txt"]);
  });
});

test("should stat the link itself when the final component is a symlink pointing outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(rig.outside, join(rig.work, "link"));
    const entry = (await call(rig, "fs.stat", { path: join(rig.work, "link") })) as { kind: string };
    assert.equal(entry.kind, "symlink");
  });
});

test("should read the whole file as base64 when no range is given", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "hello world");
    const result = (await call(rig, "fs.read", { path: join(rig.work, "a.txt") })) as { data_base64: string; total_size: number };
    assert.equal(Buffer.from(result.data_base64, "base64").toString(), "hello world");
    assert.equal(result.total_size, 11);
  });
});

test("should read only the requested segment when offset and length are given", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "hello world");
    const result = (await call(rig, "fs.read", { path: join(rig.work, "a.txt"), offset: 6, length: 3 })) as { data_base64: string; total_size: number };
    assert.equal(Buffer.from(result.data_base64, "base64").toString(), "wor");
    assert.equal(result.total_size, 11);
  });
});

test("should return at most FS_READ_MAX_BYTES per call when the file is larger", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "big.bin"), Buffer.alloc(FS_READ_MAX_BYTES + 10, 1));
    const first = (await call(rig, "fs.read", { path: join(rig.work, "big.bin") })) as { data_base64: string; total_size: number };
    assert.equal(Buffer.from(first.data_base64, "base64").length, FS_READ_MAX_BYTES);
    assert.equal(first.total_size, FS_READ_MAX_BYTES + 10);
    const rest = (await call(rig, "fs.read", { path: join(rig.work, "big.bin"), offset: FS_READ_MAX_BYTES })) as { data_base64: string };
    assert.equal(Buffer.from(rest.data_base64, "base64").length, 10);
  });
});

test("should reject fs.read with invalid params when the path is a directory", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(call(rig, "fs.read", { path: rig.work }), invalidParams);
  });
});

test("should create a file when mode is create and the file is new", async () => {
  await withExecRig(async (rig) => {
    await call(rig, "fs.write", { path: join(rig.work, "n.txt"), data_base64: b64("new"), mode: "create" });
    assert.equal(readFileSync(join(rig.work, "n.txt"), "utf8"), "new");
  });
});

test("should refuse to replace a file when mode is create and the file exists", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "n.txt"), "old");
    await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "n.txt"), data_base64: b64("new"), mode: "create" }), invalidParams);
    assert.equal(readFileSync(join(rig.work, "n.txt"), "utf8"), "old");
  });
});

test("should replace the content when mode is overwrite", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "n.txt"), "old");
    await call(rig, "fs.write", { path: join(rig.work, "n.txt"), data_base64: b64("new"), mode: "overwrite" });
    assert.equal(readFileSync(join(rig.work, "n.txt"), "utf8"), "new");
  });
});

test("should create nested directories when fs.mkdir targets a missing path", async () => {
  await withExecRig(async (rig) => {
    await call(rig, "fs.mkdir", { path: join(rig.work, "a", "b") });
    assert.ok(existsSync(join(rig.work, "a", "b")));
  });
});

test("should rename inside the work dir when both paths are inside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "x");
    await call(rig, "fs.rename", { from: join(rig.work, "a.txt"), to: join(rig.work, "b.txt") });
    assert.ok(existsSync(join(rig.work, "b.txt")) && !existsSync(join(rig.work, "a.txt")));
  });
});

test("should remove a file when path is inside the work dir", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "a.txt"), "x");
    await call(rig, "fs.remove", { path: join(rig.work, "a.txt"), recursive: false });
    assert.ok(!existsSync(join(rig.work, "a.txt")));
  });
});

test("should remove a directory tree only when recursive is true", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(join(rig.work, "d", "e"), { recursive: true });
    await assert.rejects(call(rig, "fs.remove", { path: join(rig.work, "d"), recursive: false }), invalidParams);
    await call(rig, "fs.remove", { path: join(rig.work, "d"), recursive: true });
    assert.ok(!existsSync(join(rig.work, "d")));
  });
});

test("should refuse to remove the work dir root when it is named directly", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(call(rig, "fs.remove", { path: rig.work, recursive: true }), outOfBounds);
    assert.ok(existsSync(rig.work));
  });
});

test("should remove only the link when the path is a symlink pointing outside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "keep.txt"), "x");
    symlinkSync(rig.outside, join(rig.work, "link"));
    await call(rig, "fs.remove", { path: join(rig.work, "link"), recursive: true });
    assert.ok(existsSync(join(rig.outside, "keep.txt")));
  });
});

test("should reject with -32002 when the path is outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(call(rig, "fs.list", { path: rig.outside }), outOfBounds);
    await assert.rejects(call(rig, "fs.stat", { path: rig.outside }), outOfBounds);
    await assert.rejects(call(rig, "fs.read", { path: join(rig.outside, "x") }), outOfBounds);
    await assert.rejects(call(rig, "fs.write", { path: join(rig.outside, "x"), data_base64: "", mode: "create" }), outOfBounds);
    await assert.rejects(call(rig, "fs.mkdir", { path: join(rig.outside, "x") }), outOfBounds);
    await assert.rejects(call(rig, "fs.remove", { path: join(rig.outside, "x"), recursive: true }), outOfBounds);
    await assert.rejects(call(rig, "fs.rename", { from: join(rig.work, "a"), to: join(rig.outside, "b") }), outOfBounds);
  });
});

test("should reject with -32002 when dot-dot segments climb out of the work dir", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(call(rig, "fs.list", { path: `${rig.work}/../outside` }), outOfBounds);
  });
});

test("should reject with -32002 when a sibling directory only shares the work dir name prefix", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(`${rig.work}-evil`);
    await assert.rejects(call(rig, "fs.list", { path: `${rig.work}-evil` }), outOfBounds);
  });
});

test("should reject with -32002 when the path is relative", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(call(rig, "fs.list", { path: "work" }), outOfBounds);
  });
});

test("should reject with -32002 when a symlink inside the work dir points to a directory outside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "secret.txt"), "top secret");
    symlinkSync(rig.outside, join(rig.work, "link"));
    await assert.rejects(call(rig, "fs.read", { path: join(rig.work, "link", "secret.txt") }), outOfBounds);
    await assert.rejects(call(rig, "fs.list", { path: join(rig.work, "link") }), outOfBounds);
  });
});

test("should reject with -32002 when a symlinked file inside the work dir points outside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "secret.txt"), "top secret");
    symlinkSync(join(rig.outside, "secret.txt"), join(rig.work, "peek.txt"));
    await assert.rejects(call(rig, "fs.read", { path: join(rig.work, "peek.txt") }), outOfBounds);
  });
});

test("should reject a write through a symlinked directory when it leads outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(rig.outside, join(rig.work, "link"));
    await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "link", "new.txt"), data_base64: b64("x"), mode: "create" }), outOfBounds);
    assert.ok(!existsSync(join(rig.outside, "new.txt")));
  });
});

test("should reject a write to a not yet existing path under an escaping symlink", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(rig.outside, join(rig.work, "link"));
    await assert.rejects(call(rig, "fs.mkdir", { path: join(rig.work, "link", "deep", "er") }), outOfBounds);
  });
});

test("should allow a symlink inside the work dir when its target is also inside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.work, "real.txt"), "ok");
    symlinkSync(join(rig.work, "real.txt"), join(rig.work, "alias.txt"));
    const result = (await call(rig, "fs.read", { path: join(rig.work, "alias.txt") })) as { data_base64: string };
    assert.equal(Buffer.from(result.data_base64, "base64").toString(), "ok");
  });
});

test("should grant each configured work dir when several are whitelisted", async () => {
  await withExecRig(async (rig) => {
    const { mergeConfig } = await import("../src/link/node-config.ts");
    mergeConfig(rig.layout, { work_dirs: [rig.work, rig.outside] });
    const result = (await call(rig, "fs.list", { path: rig.outside })) as { entries: unknown[] };
    assert.deepEqual(result.entries, []);
  });
});

test("should fall back to work_dir when work_dirs is not configured", async () => {
  await withExecRig(async (rig) => {
    const { mergeConfig } = await import("../src/link/node-config.ts");
    mergeConfig(rig.layout, { work_dirs: [], work_dir: rig.work });
    await call(rig, "fs.list", { path: rig.work });
    await assert.rejects(call(rig, "fs.list", { path: rig.outside }), outOfBounds);
  });
});

test("should reject everything with -32002 when the node has no work dirs", async () => {
  await withExecRig(
    async (rig) => {
      await assert.rejects(call(rig, "fs.list", { path: rig.work }), outOfBounds);
    },
    { work_dirs: [] },
  );
});

test("should reject fs.write overwrite with -32002 when the final component is a dangling symlink to outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(join(rig.outside, "planted.txt"), join(rig.work, "dl"));
    await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "dl"), data_base64: b64("x"), mode: "overwrite" }), outOfBounds);
    assert.ok(!existsSync(join(rig.outside, "planted.txt")));
  });
});

test("should reject fs.write create with -32002 when the final component is a dangling symlink to outside", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(join(rig.outside, "planted.txt"), join(rig.work, "dl"));
    await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "dl"), data_base64: b64("x"), mode: "create" }), outOfBounds);
    assert.ok(!existsSync(join(rig.outside, "planted.txt")));
  });
});

test("should reject fs.write and fs.mkdir with -32002 when a dangling symlink is an intermediate component", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(join(rig.outside, "gone"), join(rig.work, "dl"));
    await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "dl", "f.txt"), data_base64: b64("x"), mode: "overwrite" }), outOfBounds);
    await assert.rejects(call(rig, "fs.mkdir", { path: join(rig.work, "dl", "sub") }), outOfBounds);
    assert.ok(!existsSync(join(rig.outside, "gone")));
  });
});

test("should reject fs.write with -32002 when a symlink to an existing outside file is the final component", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "victim.txt"), "keep");
    symlinkSync(join(rig.outside, "victim.txt"), join(rig.work, "ln"));
    for (const mode of ["create", "overwrite"]) {
      await assert.rejects(call(rig, "fs.write", { path: join(rig.work, "ln"), data_base64: b64("x"), mode }), outOfBounds);
    }
    assert.equal(readFileSync(join(rig.outside, "victim.txt"), "utf8"), "keep");
  });
});

test("should replace only the link when fs.rename targets a symlink destination pointing outside", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(rig.outside, "victim.txt"), "keep");
    writeFileSync(join(rig.work, "a.txt"), "new");
    symlinkSync(join(rig.outside, "victim.txt"), join(rig.work, "ln"));
    await call(rig, "fs.rename", { from: join(rig.work, "a.txt"), to: join(rig.work, "ln") });
    assert.equal(readFileSync(join(rig.outside, "victim.txt"), "utf8"), "keep");
    assert.equal(readFileSync(join(rig.work, "ln"), "utf8"), "new");
  });
});

test("should reject fs.rename with -32002 when the destination is a work dir root", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(join(rig.work, "d"));
    await assert.rejects(call(rig, "fs.rename", { from: join(rig.work, "d"), to: rig.work }), outOfBounds);
  });
});

test("should remove only the dangling link when fs.remove targets it", async () => {
  await withExecRig(async (rig) => {
    symlinkSync(join(rig.outside, "gone"), join(rig.work, "dl"));
    await call(rig, "fs.remove", { path: join(rig.work, "dl"), recursive: false });
    assert.throws(() => lstatSync(join(rig.work, "dl")));
  });
});

test("should still write a brand new file in a new subdirectory when no symlink is involved", async () => {
  await withExecRig(async (rig) => {
    mkdirSync(join(rig.work, "sub"));
    await call(rig, "fs.write", { path: join(rig.work, "sub", "new.txt"), data_base64: b64("ok"), mode: "overwrite" });
    assert.equal(readFileSync(join(rig.work, "sub", "new.txt"), "utf8"), "ok");
  });
});
