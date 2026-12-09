import assert from "node:assert/strict";
import { appendFileSync, closeSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import type { DatabaseSync, SQLInputValue, StatementSync } from "node:sqlite";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { openDatabase } from "../src/store/db.ts";
import { listUnreportedAudit } from "../src/store/repos.ts";
import { StreamLog, type StreamLogOptions } from "../src/streams/stream-log.ts";

const SMALL_SEGMENT_BYTES = 120;
const DAY_MS = 24 * 60 * 60 * 1000;

let home: string;
let db: DatabaseSync;
let root: string;
let log: StreamLog;

function makeLog(options: StreamLogOptions = {}, database: DatabaseSync = db): StreamLog {
  const made = new StreamLog(database, root, { segmentBytes: SMALL_SEGMENT_BYTES, flushIntervalMs: 60_000, ...options });
  made.recover();
  return made;
}

async function collect(channel: string, afterSeq = 0) {
  const out: { seq: number; ts: number; data: string }[] = [];
  for await (const record of log.read(channel, afterSeq)) out.push(record);
  return out;
}

function indexRows(channel: string) {
  return db.prepare("SELECT * FROM stream_index WHERE channel = ? ORDER BY seq").all(channel);
}

function segmentFiles(channel: string): string[] {
  return readdirSync(join(root, channel)).sort();
}

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "open-workd-stream-"));
  root = join(home, "streams");
  db = openDatabase(join(home, "open-workd.db"));
  log = makeLog();
});
afterEach(() => {
  log.close();
  db.close();
  rmSync(home, { recursive: true, force: true });
});

test("should assign consecutive seq starting at 1 when appending to a channel", () => {
  const seqs = [log.append("a", "x").seq, log.append("a", "y").seq, log.append("a", "z").seq];
  assert.deepEqual(seqs, [1, 2, 3]);
});

test("should keep seq independent per channel when appending to two channels", () => {
  log.append("a", "x");
  log.append("a", "y");
  assert.equal(log.append("b", "x").seq, 1);
});

test("should reject the channel when its name is illegal", () => {
  for (const name of ["", "../evil", "a/b", "a b", "..", ".", "x".repeat(129)]) {
    assert.throws(() => log.append(name, "x"), /invalid channel/, name);
  }
});

test("should index byte offsets rather than character counts when data is multibyte", () => {
  log.append("a", "中文");
  log.append("a", "next");
  const rows = indexRows("a") as { offset: number; length: number }[];
  assert.equal(rows[1]!.offset, rows[0]!.length);
  const file = readFileSync(join(root, "a", segmentFiles("a")[0]!));
  assert.equal(rows[0]!.length + rows[1]!.length, file.length);
});

test("should name the segment by zero padded start seq and use private modes when creating files", () => {
  log.append("a", "x");
  assert.deepEqual(segmentFiles("a"), ["00000000000000000001.log"]);
  assert.equal(statSync(join(root, "a")).mode & 0o777, 0o700);
  assert.equal(statSync(join(root, "a", "00000000000000000001.log")).mode & 0o777, 0o600);
});

test("should roll to a new segment and read across segments when the segment size is exceeded", async () => {
  for (let i = 1; i <= 8; i++) log.append("a", `payload-${i}`);
  assert.ok(segmentFiles("a").length > 1);
  const records = await collect("a");
  assert.deepEqual(records.map((r) => r.seq), [1, 2, 3, 4, 5, 6, 7, 8]);
  assert.equal(records[7]!.data, "payload-8");
});

test("should start after the given seq when reading with afterSeq", async () => {
  for (let i = 1; i <= 8; i++) log.append("a", `payload-${i}`);
  assert.deepEqual((await collect("a", 5)).map((r) => r.seq), [6, 7, 8]);
  assert.deepEqual(await collect("a", 8), []);
});

test("should fill the missing index rows when recover runs after an index write failed", async () => {
  let failIndexWrites = false;
  // Index inserts are prepared once and reused, so the fault is injected when the statement runs.
  const failingRun = (statement: StatementSync): StatementSync =>
    new Proxy(statement, {
      get(target, prop) {
        if (prop === "run") {
          return (...params: SQLInputValue[]) => {
            if (failIndexWrites) throw new Error("disk full");
            return target.run(...params);
          };
        }
        const value = Reflect.get(target, prop, target) as unknown;
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
  const flaky = new Proxy(db, {
    get(target, prop) {
      if (prop === "prepare") {
        return (sql: string) => {
          const statement = target.prepare(sql);
          return /insert into "stream_index"/i.test(sql) ? failingRun(statement) : statement;
        };
      }
      const value = Reflect.get(target, prop, target) as unknown;
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  log.close();
  log = makeLog({}, flaky);
  log.append("a", "one");
  failIndexWrites = true;
  // Drizzle wraps driver errors in DrizzleQueryError; the injected failure is its cause.
  assert.throws(() => log.append("a", "two"), (error: Error) => error.cause instanceof Error && /disk full/.test(error.cause.message));
  failIndexWrites = false;
  assert.equal(indexRows("a").length, 1);
  log.recover();
  assert.deepEqual((await collect("a")).map((r) => r.data), ["one", "two"]);
  assert.equal(log.append("a", "three").seq, 3);
});

test("should truncate the partial last line and audit it when recover finds a torn write", async () => {
  log.append("a", "one");
  log.close();
  const file = join(root, "a", segmentFiles("a")[0]!);
  const intact = statSync(file).size;
  appendFileSync(file, '{"seq":2,"ts":1,"da');
  log = makeLog();
  log.recover();
  assert.equal(statSync(file).size, intact);
  assert.equal(listUnreportedAudit(db).filter((e) => e.action === "stream.truncate_partial").length, 1);
  assert.equal(log.append("a", "two").seq, 2);
  assert.deepEqual((await collect("a")).map((r) => r.data), ["one", "two"]);
});

test("should delete index rows and audit them when they point at a missing file", () => {
  log.append("a", "one");
  db.prepare("INSERT INTO stream_index(channel, seq, segment, offset, length, ts) VALUES ('a', 2, '00000000000000000099.log', 0, 10, 1)").run();
  db.prepare("INSERT INTO stream_index(channel, seq, segment, offset, length, ts) VALUES ('a', 3, '00000000000000000001.log', 99999, 10, 1)").run();
  log.recover();
  assert.equal(indexRows("a").length, 1);
  assert.ok(listUnreportedAudit(db).some((e) => e.action === "stream.index_orphan"));
});

test("should reproduce the original index when rebuildIndex runs after the index tables were wiped", () => {
  for (let i = 1; i <= 8; i++) log.append("a", `payload-${i}`);
  const before = indexRows("a");
  db.exec("DELETE FROM stream_index");
  log.rebuildIndex("a");
  assert.deepEqual(indexRows("a"), before);
});

test("should keep the ack cursor and recreate a missing one when rebuildIndex runs", () => {
  log.append("a", "one");
  log.ack("a", 1);
  log.rebuildIndex("a");
  assert.equal(cursor("a")?.acked_seq, 1);
  db.exec("DELETE FROM stream_cursor");
  log.rebuildIndex("a");
  assert.equal(cursor("a")?.state, "open");
});

function cursor(channel: string) {
  return db.prepare("SELECT * FROM stream_cursor WHERE channel = ?").get(channel) as
    | { acked_seq: number; state: string; ended_at: string | null }
    | undefined;
}

test("should never move the ack cursor backwards when acking a lower seq", () => {
  for (let i = 0; i < 5; i++) log.append("a", "x");
  log.ack("a", 4);
  log.ack("a", 2);
  assert.equal(cursor("a")?.acked_seq, 4);
});

test("should keep segment files when acking", () => {
  log.append("a", "x");
  log.ack("a", 1);
  assert.equal(segmentFiles("a").length, 1);
});

test("should mark the channel ended with a timestamp when end is called", () => {
  log.append("a", "x");
  log.end("a");
  assert.equal(cursor("a")?.state, "ended");
  assert.ok(cursor("a")?.ended_at);
});

test("should report max seq and channel list when asked", () => {
  log.append("a", "x");
  log.append("a", "y");
  log.append("b", "x");
  assert.equal(log.maxSeq("a"), 2);
  assert.equal(log.maxSeq("nope"), 0);
  assert.deepEqual(log.channels().sort(), ["a", "b"]);
});

test("should count only unacked bytes and flag overflow when backlog exceeds the limit", () => {
  log.close();
  log = makeLog({ backlogLimitBytes: 100 });
  log.append("a", "x");
  assert.equal(log.overBacklog("a"), false);
  log.append("a", "y");
  log.append("a", "z");
  const total = log.backlogBytes("a");
  assert.ok(total > 100);
  assert.equal(log.overBacklog("a"), true);
  log.ack("a", 3);
  assert.equal(log.backlogBytes("a"), 0);
  assert.equal(log.overBacklog("a"), false);
});

test("should purge only channels that are ended, fully acked and past retention", () => {
  log.close();
  log = makeLog({ retentionMs: DAY_MS });
  for (const name of ["done", "open", "unacked", "fresh"]) {
    log.append(name, "x");
    log.append(name, "y");
  }
  for (const name of ["done", "open", "fresh"]) log.ack(name, 2);
  log.ack("unacked", 1);
  for (const name of ["done", "unacked", "fresh"]) log.end(name);
  const endedAt = Date.parse(cursor("done")!.ended_at!);
  db.prepare("UPDATE stream_cursor SET ended_at = ? WHERE channel = 'fresh'").run(new Date(endedAt + DAY_MS).toISOString());
  const purged = log.purge(endedAt + DAY_MS + 1000);
  assert.deepEqual(purged, ["done"]);
  assert.equal(existsSync(join(root, "done")), false);
  assert.equal(indexRows("done").length, 0);
  assert.equal(cursor("done"), undefined);
  for (const name of ["open", "unacked", "fresh"]) assert.equal(existsSync(join(root, name)), true, name);
});

test("should flush without error and stop its timer when closed", () => {
  log.append("a", "x");
  log.flush();
  log.close();
  log.close();
});

test("should restore kind from the files when rebuildIndex runs after the index was wiped", () => {
  log.append("a", "one", "stdout");
  log.append("a", "two");
  log.append("a", "three", "exit");
  const before = indexRows("a");
  db.exec("DELETE FROM stream_index");
  log.rebuildIndex("a");
  assert.deepEqual(indexRows("a"), before);
  assert.deepEqual((before as { kind: string | null }[]).map((r) => r.kind), ["stdout", null, "exit"]);
});

test("should refuse to append when recover has not run on this instance", () => {
  const fresh = new StreamLog(db, root, { flushIntervalMs: 60_000 });
  try {
    assert.throws(() => fresh.append("a", "x"), /recover\(\) must run/);
  } finally {
    fresh.close();
  }
});

test("should stop at a seq gap and resume exactly at a segment boundary when reading", async () => {
  for (let i = 1; i <= 8; i++) log.append("a", `payload-${i}`);
  const rows = indexRows("a") as { seq: number; segment: string }[];
  const boundary = rows.findIndex((row, idx) => idx > 0 && row.segment !== rows[idx - 1]!.segment);
  assert.ok(boundary > 0);
  const lastOfFirstSegment = rows[boundary - 1]!.seq;
  assert.deepEqual((await collect("a", lastOfFirstSegment)).map((r) => r.seq), rows.slice(boundary).map((r) => r.seq));
  db.prepare("DELETE FROM stream_index WHERE channel = 'a' AND seq = 5").run();
  assert.deepEqual((await collect("a")).map((r) => r.seq), [1, 2, 3, 4]);
  assert.deepEqual((await collect("a", 5)).map((r) => r.seq), [6, 7, 8]);
});

test("should read every record in order when more rows than one batch exist", async () => {
  log.close();
  log = makeLog({ segmentBytes: 1024 * 1024 });
  for (let i = 1; i <= 1200; i++) log.append("a", `p${i}`);
  const seqs = (await collect("a")).map((r) => r.seq);
  assert.equal(seqs.length, 1200);
  assert.equal(seqs[1199], 1200);
});

interface InternalLog {
  states: Map<string, { fd: number | undefined }>;
}

test("should record the failure without throwing when the background flush hits a bad fd", async () => {
  log.close();
  log = makeLog({ flushIntervalMs: 10 });
  log.append("a", "x");
  const state = (log as unknown as InternalLog).states.get("a")!;
  const fd = state.fd!;
  closeSync(fd);
  await new Promise((resolve) => setTimeout(resolve, 80));
  assert.ok(log.lastFlushError);
  assert.equal(listUnreportedAudit(db).filter((e) => e.action === "stream.flush_failed").length, 1);
  state.fd = undefined;
});

test("should leave no stale fd and recover on the next append when a roll fails to open the new segment", async () => {
  log.append("a", "payload-1");
  log.append("a", "payload-2");
  // Block the next segment's name with a directory so openSync fails after the old fd was closed.
  const blocker = join(root, "a", "00000000000000000003.log");
  mkdirSync(blocker);
  assert.throws(() => log.append("a", "payload-3"));
  assert.doesNotThrow(() => log.flush());
  rmSync(blocker, { recursive: true });
  assert.equal(log.append("a", "payload-3").seq, 3);
  assert.deepEqual((await collect("a")).map((r) => r.seq), [1, 2, 3]);
});
