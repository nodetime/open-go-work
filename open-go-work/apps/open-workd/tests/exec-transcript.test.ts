import assert from "node:assert/strict";
import { mkdirSync, readdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { ERROR_CODES } from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../src/link/rpc-error.ts";
import { withExecRig, type ExecRig } from "./exec-rig.ts";

const SID = "3f2b8c1e-9a4d-4e7b-b1c2-5d6e7f8a9b0c";
const OTHER_SID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";
const MAIN = `${SID}.jsonl`;

const hasCode = (code: number) => (error: unknown): boolean => error instanceof RpcError && error.code === code;
const call = (rig: ExecRig, method: string, params: unknown): Promise<unknown> => rig.host.request(method, params);
const decode = (data: string): string => Buffer.from(data, "base64").toString("utf8");

/** Where Claude Code keeps this cwd's transcripts: every non-alphanumeric character becomes '-'. */
function projectDir(rig: ExecRig, cwd = rig.work): string {
  const dir = join(rig.claude, "projects", cwd.replace(/[^A-Za-z0-9]/g, "-"));
  mkdirSync(dir, { recursive: true });
  return dir;
}

type ListResult = { files: { rel: string; size: number }[]; truncated: boolean };

test("should list the main transcript and session artifacts when the session exists under the cwd", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), "{\"a\":1}\n");
    mkdirSync(join(dir, SID, "subagents", "workflows", "wf_r1"), { recursive: true });
    writeFileSync(join(dir, SID, "subagents", "agent-x1.jsonl"), "{}\n");
    writeFileSync(join(dir, SID, "subagents", "workflows", "wf_r1", "journal.jsonl"), "{}\n{}\n");
    writeFileSync(join(dir, SID, "notes.txt"), "not a transcript artifact");
    writeFileSync(join(dir, `${OTHER_SID}.jsonl`), "{}\n");
    const result = (await call(rig, "transcript.list", { cwd: rig.work, session_id: SID })) as ListResult;
    assert.deepEqual(
      result.files.map((file) => [file.rel, file.size]),
      [
        [MAIN, 8],
        [`${SID}/subagents/agent-x1.jsonl`, 3],
        [`${SID}/subagents/workflows/wf_r1/journal.jsonl`, 6],
      ],
    );
    assert.equal(result.truncated, false);
  });
});

test("should return no files when the session has no transcript on this node", async () => {
  await withExecRig(async (rig) => {
    projectDir(rig);
    const result = (await call(rig, "transcript.list", { cwd: rig.work, session_id: SID })) as ListResult;
    assert.deepEqual(result, { files: [], truncated: false });
  });
});

test("should find the session by id when its project dir does not follow the cwd naming rule", async () => {
  await withExecRig(async (rig) => {
    const odd = join(rig.claude, "projects", "-renamed-by-a-newer-claude-code");
    mkdirSync(odd, { recursive: true });
    writeFileSync(join(odd, MAIN), "{}\n");
    const result = (await call(rig, "transcript.list", { cwd: rig.work, session_id: SID })) as ListResult;
    assert.deepEqual(result.files.map((file) => file.rel), [MAIN]);
  });
});

test("should reject with path out of bounds when the cwd is outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    await assert.rejects(
      call(rig, "transcript.list", { cwd: rig.outside, session_id: SID }),
      hasCode(ERROR_CODES.pathOutOfBounds),
    );
  });
});

test("should return the requested byte range and total size when reading a transcript", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(projectDir(rig), MAIN), "line-one\nline-two\n");
    const result = (await call(rig, "transcript.read", {
      cwd: rig.work, session_id: SID, rel: MAIN, offset: 9, length: 100,
    })) as { data_base64: string; total_size: number };
    assert.equal(decode(result.data_base64), "line-two\n");
    assert.equal(result.total_size, 18);
  });
});

test("should reject with invalid params when the rel names another session", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(projectDir(rig), `${OTHER_SID}.jsonl`), "{}\n");
    writeFileSync(join(projectDir(rig), MAIN), "{}\n");
    await assert.rejects(
      call(rig, "transcript.read", { cwd: rig.work, session_id: SID, rel: `${OTHER_SID}.jsonl`, offset: 0, length: 10 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
  });
});

test("should refuse to follow a symlink when an artifact in the session area points elsewhere", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), "{}\n");
    mkdirSync(join(dir, SID));
    writeFileSync(join(rig.outside, "secret.jsonl"), "secret\n");
    symlinkSync(join(rig.outside, "secret.jsonl"), join(dir, SID, "leak.jsonl"));
    const listed = (await call(rig, "transcript.list", { cwd: rig.work, session_id: SID })) as ListResult;
    assert.deepEqual(listed.files.map((file) => file.rel), [MAIN]);
    await assert.rejects(
      call(rig, "transcript.read", { cwd: rig.work, session_id: SID, rel: `${SID}/leak.jsonl`, offset: 0, length: 10 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
  });
});

test("should cut the transcript to the given length and keep a backup when the size matches", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), "keep\ndrop\n");
    const result = await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: 10, length: 5 });
    assert.deepEqual(result, { ok: true });
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), "keep\n");
    const backups = readdirSync(dir).filter((name) => name.startsWith(`${SID}.rewind-`) && name.endsWith(".bak"));
    assert.equal(backups.length, 1);
    assert.equal(readFileSync(join(dir, backups[0] ?? ""), "utf8"), "keep\ndrop\n");
  });
});

test("should refuse with transcript changed when the size no longer matches", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), "keep\ndrop\nlate write\n");
    await assert.rejects(
      call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: 10, length: 5 }),
      hasCode(ERROR_CODES.transcriptChanged),
    );
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), "keep\ndrop\nlate write\n");
  });
});

test("should leave a single newline when cutting the transcript to zero bytes", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), "only\n");
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: 5, length: 0 });
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), "\n");
  });
});

test("should keep only the newest three backups when cutting repeatedly", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    for (const stamp of [1700000100, 1700000200, 1700000300, 1700000400]) {
      writeFileSync(join(dir, `${SID}.rewind-${stamp}.bak`), "old");
    }
    writeFileSync(join(dir, MAIN), "a\nb\n");
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: 4, length: 2 });
    const backups = readdirSync(dir).filter((name) => name.endsWith(".bak")).sort();
    assert.equal(backups.length, 3);
    assert.ok(!backups.includes(`${SID}.rewind-1700000100.bak`));
    assert.ok(!backups.includes(`${SID}.rewind-1700000200.bak`));
  });
});
