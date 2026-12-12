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
const bytes = (text: string): number => Buffer.byteLength(text);

/** One transcript row the way Claude Code writes it: every conversation row records the session's cwd. */
const row = (cwd: string, text: string): string => `${JSON.stringify({ type: "user", cwd, message: { content: text } })}\n`;
/** Rows Claude Code writes without a cwd (summaries, snapshots) come first in some transcripts. */
const meta = (): string => `${JSON.stringify({ type: "summary", summary: "x" })}\n`;

/** Where Claude Code keeps a cwd's transcripts: every non-alphanumeric character becomes '-'. */
function projectDir(rig: ExecRig, cwd = rig.work): string {
  const dir = join(rig.claude, "projects", cwd.replace(/[^A-Za-z0-9]/g, "-"));
  mkdirSync(dir, { recursive: true });
  return dir;
}

type ListResult = { files: { rel: string; size: number }[]; truncated: boolean };
const list = async (rig: ExecRig, cwd = rig.work): Promise<ListResult> =>
  (await call(rig, "transcript.list", { cwd, session_id: SID })) as ListResult;

test("should list the main transcript and session artifacts when the session exists under the cwd", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const main = meta() + row(rig.work, "hi");
    writeFileSync(join(dir, MAIN), main);
    mkdirSync(join(dir, SID, "subagents", "workflows", "wf_r1"), { recursive: true });
    writeFileSync(join(dir, SID, "subagents", "agent-x1.jsonl"), "{}\n");
    writeFileSync(join(dir, SID, "subagents", "workflows", "wf_r1", "journal.jsonl"), "{}\n{}\n");
    writeFileSync(join(dir, SID, "notes.txt"), "not a transcript artifact");
    writeFileSync(join(dir, `${OTHER_SID}.jsonl`), row(rig.work, "other"));
    const result = await list(rig);
    assert.deepEqual(
      result.files.map((file) => [file.rel, file.size]),
      [
        [MAIN, bytes(main)],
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
    assert.deepEqual(await list(rig), { files: [], truncated: false });
  });
});

test("should find the session by id when its dir name breaks the naming rule but it ran inside the work dirs", async () => {
  await withExecRig(async (rig) => {
    const odd = join(rig.claude, "projects", "-renamed-by-a-newer-claude-code");
    mkdirSync(odd, { recursive: true });
    writeFileSync(join(odd, MAIN), row(rig.work, "hi"));
    assert.deepEqual((await list(rig)).files.map((file) => file.rel), [MAIN]);
  });
});

test("should not serve a session that ran outside the work dirs when its dir name collides with the cwd's", async () => {
  await withExecRig(async (rig) => {
    // Names are lossy (/a/b-c and /a/b/c share one), so the name alone proves nothing about the session.
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), row(rig.outside, "private"));
    assert.deepEqual(await list(rig), { files: [], truncated: false });
    await assert.rejects(
      call(rig, "transcript.read", { cwd: rig.work, session_id: SID, rel: MAIN, offset: 0, length: 10 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
    await assert.rejects(
      call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(row(rig.outside, "private")), length: 0 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
  });
});

test("should not serve a session found by id elsewhere when it ran outside the work dirs", async () => {
  await withExecRig(async (rig) => {
    const elsewhere = join(rig.claude, "projects", "-home-owner-private");
    mkdirSync(elsewhere, { recursive: true });
    writeFileSync(join(elsewhere, MAIN), row(rig.outside, "private"));
    assert.deepEqual(await list(rig), { files: [], truncated: false });
  });
});

test("should refuse a session whose transcript records no cwd at all", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(projectDir(rig), MAIN), meta());
    assert.deepEqual(await list(rig), { files: [], truncated: false });
  });
});

test("should refuse to follow the project dir when it is itself a symlink", async () => {
  await withExecRig(async (rig) => {
    const real = join(rig.outside, "transcripts");
    mkdirSync(real);
    writeFileSync(join(real, MAIN), row(rig.work, "hi"));
    mkdirSync(join(rig.claude, "projects"), { recursive: true });
    symlinkSync(real, join(rig.claude, "projects", rig.work.replace(/[^A-Za-z0-9]/g, "-")));
    assert.deepEqual(await list(rig), { files: [], truncated: false });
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
    const first = row(rig.work, "line-one");
    const second = row(rig.work, "line-two");
    writeFileSync(join(projectDir(rig), MAIN), first + second);
    const result = (await call(rig, "transcript.read", {
      cwd: rig.work, session_id: SID, rel: MAIN, offset: bytes(first), length: 4096,
    })) as { data_base64: string; total_size: number };
    assert.equal(decode(result.data_base64), second);
    assert.equal(result.total_size, bytes(first + second));
  });
});

test("should reject with invalid params when the rel names another session", async () => {
  await withExecRig(async (rig) => {
    writeFileSync(join(projectDir(rig), `${OTHER_SID}.jsonl`), row(rig.work, "other"));
    writeFileSync(join(projectDir(rig), MAIN), row(rig.work, "mine"));
    await assert.rejects(
      call(rig, "transcript.read", { cwd: rig.work, session_id: SID, rel: `${OTHER_SID}.jsonl`, offset: 0, length: 10 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
  });
});

test("should refuse to follow a symlink when an artifact in the session area points elsewhere", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    writeFileSync(join(dir, MAIN), row(rig.work, "hi"));
    mkdirSync(join(dir, SID));
    writeFileSync(join(rig.outside, "secret.jsonl"), "secret\n");
    symlinkSync(join(rig.outside, "secret.jsonl"), join(dir, SID, "leak.jsonl"));
    assert.deepEqual((await list(rig)).files.map((file) => file.rel), [MAIN]);
    await assert.rejects(
      call(rig, "transcript.read", { cwd: rig.work, session_id: SID, rel: `${SID}/leak.jsonl`, offset: 0, length: 10 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
  });
});

test("should cut the transcript to the given length and keep a backup when the size matches", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const keep = row(rig.work, "keep");
    const whole = keep + row(rig.work, "drop");
    writeFileSync(join(dir, MAIN), whole);
    const result = await call(rig, "transcript.truncate", {
      cwd: rig.work, session_id: SID, expected_size: bytes(whole), length: bytes(keep),
    });
    assert.deepEqual(result, { ok: true });
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), keep);
    const backups = readdirSync(dir).filter((name) => name.startsWith(`${SID}.rewind-`) && name.endsWith(".bak"));
    assert.equal(backups.length, 1);
    assert.equal(readFileSync(join(dir, backups[0] ?? ""), "utf8"), whole);
  });
});

test("should refuse with transcript changed when the size no longer matches", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const keep = row(rig.work, "keep");
    const measured = keep + row(rig.work, "drop");
    const now = measured + row(rig.work, "late write");
    writeFileSync(join(dir, MAIN), now);
    await assert.rejects(
      call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(measured), length: bytes(keep) }),
      hasCode(ERROR_CODES.transcriptChanged),
    );
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), now);
  });
});

test("should refuse a cut that does not land on a line boundary", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const whole = row(rig.work, "keep") + row(rig.work, "drop");
    writeFileSync(join(dir, MAIN), whole);
    await assert.rejects(
      call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(whole), length: 5 }),
      hasCode(JSONRPC_INVALID_PARAMS),
    );
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), whole);
  });
});

test("should leave a single newline when cutting the transcript to zero bytes", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const only = row(rig.work, "only");
    writeFileSync(join(dir, MAIN), only);
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(only), length: 0 });
    assert.equal(readFileSync(join(dir, MAIN), "utf8"), "\n");
  });
});

test("should keep both originals when two cuts land within the same second", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    const a = row(rig.work, "a");
    const b = row(rig.work, "b");
    writeFileSync(join(dir, MAIN), a + b + row(rig.work, "c"));
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(a + b + row(rig.work, "c")), length: bytes(a + b) });
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(a + b), length: bytes(a) });
    const originals = readdirSync(dir)
      .filter((name) => name.endsWith(".bak"))
      .map((name) => readFileSync(join(dir, name), "utf8"))
      .sort();
    assert.deepEqual(originals, [a + b, a + b + row(rig.work, "c")].sort());
  });
});

test("should keep only the newest three backups when cutting repeatedly", async () => {
  await withExecRig(async (rig) => {
    const dir = projectDir(rig);
    for (const stamp of [1700000100, 1700000200, 1700000300, 1700000400]) {
      writeFileSync(join(dir, `${SID}.rewind-${stamp}.bak`), "old");
    }
    const keep = row(rig.work, "a");
    const whole = keep + row(rig.work, "b");
    writeFileSync(join(dir, MAIN), whole);
    await call(rig, "transcript.truncate", { cwd: rig.work, session_id: SID, expected_size: bytes(whole), length: bytes(keep) });
    const backups = readdirSync(dir).filter((name) => name.endsWith(".bak")).sort();
    assert.equal(backups.length, 3);
    assert.ok(!backups.includes(`${SID}.rewind-1700000100.bak`));
    assert.ok(!backups.includes(`${SID}.rewind-1700000200.bak`));
  });
});
