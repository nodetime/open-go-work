import {
  chmodSync,
  closeSync,
  existsSync,
  fsyncSync,
  ftruncateSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  readSync,
  rmSync,
  statSync,
  writeSync,
} from "node:fs";
import type { DatabaseSync } from "node:sqlite";
import { join } from "node:path";
import { and, asc, eq, gt, isNotNull, max, sql, sum } from "drizzle-orm";
import { orm, type Orm } from "../store/orm.ts";
import { appendAudit } from "../store/repos.ts";
import { streamCursor, streamIndex } from "../store/schema.ts";

const MIB = 1024 * 1024;
const DAY_MS = 24 * 60 * 60 * 1000;
const CHANNEL_PATTERN = /^[A-Za-z0-9._-]{1,128}$/;
const SEGMENT_SUFFIX = ".log";
const SEGMENT_SEQ_DIGITS = 20;
const NEWLINE = 0x0a;
const DIR_MODE = 0o700;
const FILE_MODE = 0o600;
const STATE_OPEN = "open";
const STATE_ENDED = "ended";

export interface StreamLogOptions {
  segmentBytes?: number;
  backlogLimitBytes?: number;
  flushIntervalMs?: number;
  retentionMs?: number;
}

export interface StreamRecord {
  seq: number;
  ts: number;
  data: string;
  kind?: string;
}

interface IndexLocation {
  seq: number;
  segment: string;
  offset: number;
  length: number;
}

interface IndexRow extends IndexLocation {
  ts: number;
  kind: string | null;
}

interface ChannelState {
  nextSeq: number;
  segment: string | undefined;
  segmentSize: number;
  fd: number | undefined;
}

const READ_BATCH_ROWS = 512;

const excluded = (column: string) => sql.raw(`excluded."${column}"`);

// Hot-path statements are compiled once per StreamLog and reused: read() pages through the index
// with one query per batch, and every append() inserts an index row and ensures the cursor.
function prepareHotQueries(db: Orm) {
  return {
    nextBatch: db
      .select({ seq: streamIndex.seq, segment: streamIndex.segment, offset: streamIndex.offset, length: streamIndex.length })
      .from(streamIndex)
      .where(and(eq(streamIndex.channel, sql.placeholder("channel")), gt(streamIndex.seq, sql.placeholder("afterSeq"))))
      .orderBy(asc(streamIndex.seq))
      .limit(sql.placeholder("limit"))
      .prepare(),
    // Upsert keyed on (channel, seq): same effect as the former INSERT OR REPLACE, the index row is rebuilt from the file.
    insertIndex: db
      .insert(streamIndex)
      .values({
        channel: sql.placeholder("channel"),
        seq: sql.placeholder("seq"),
        segment: sql.placeholder("segment"),
        offset: sql.placeholder("offset"),
        length: sql.placeholder("length"),
        ts: sql.placeholder("ts"),
        kind: sql.placeholder("kind"),
      })
      .onConflictDoUpdate({
        target: [streamIndex.channel, streamIndex.seq],
        set: {
          segment: excluded(streamIndex.segment.name),
          offset: excluded(streamIndex.offset.name),
          length: excluded(streamIndex.length.name),
          ts: excluded(streamIndex.ts.name),
          kind: excluded(streamIndex.kind.name),
        },
      })
      .prepare(),
    ensureCursor: db
      .insert(streamCursor)
      .values({ channel: sql.placeholder("channel"), ackedSeq: 0, state: STATE_OPEN, updatedAt: sql.placeholder("updatedAt") })
      .onConflictDoNothing()
      .prepare(),
  };
}

// Rows of one segment whose bytes are back to back can be fetched with a single read.
function contiguousRuns(rows: IndexLocation[]): IndexLocation[][] {
  const runs: IndexLocation[][] = [];
  for (const row of rows) {
    const run = runs.at(-1);
    const previous = run?.at(-1);
    if (run && previous && previous.segment === row.segment && previous.offset + previous.length === row.offset && previous.seq + 1 === row.seq) {
      run.push(row);
    } else {
      runs.push([row]);
    }
  }
  return runs;
}

const toSegmentName = (startSeq: number): string => `${String(startSeq).padStart(SEGMENT_SEQ_DIGITS, "0")}${SEGMENT_SUFFIX}`;

function assertChannel(channel: string): void {
  // "." and ".." match the character class but would escape or alias the streams dir.
  if (!CHANNEL_PATTERN.test(channel) || /^\.+$/.test(channel)) {
    throw new Error(`invalid channel name: ${JSON.stringify(channel.slice(0, 40))}`);
  }
}

function parseLine(line: Buffer, context: string): StreamRecord {
  try {
    const parsed = JSON.parse(line.toString("utf8")) as Partial<StreamRecord>;
    if (typeof parsed.seq !== "number" || typeof parsed.ts !== "number" || typeof parsed.data !== "string") {
      throw new Error("missing seq/ts/data");
    }
    return { seq: parsed.seq, ts: parsed.ts, data: parsed.data, ...(typeof parsed.kind === "string" ? { kind: parsed.kind } : {}) };
  } catch (error) {
    throw new Error(`corrupt stream line at ${context}`, { cause: error });
  }
}

/**
 * Append-only segment files are the raw source of truth; stream_index is a rebuildable fast path.
 * Write order is file first, index second, so a crash can only leave the index behind the file,
 * which recover() repairs. Callers must run recover() once before appending after a restart.
 */
export class StreamLog {
  private readonly db: DatabaseSync;
  private readonly orm: Orm;
  private readonly hot: ReturnType<typeof prepareHotQueries>;
  private readonly root: string;
  private readonly segmentBytes: number;
  private readonly backlogLimitBytes: number;
  private readonly retentionMs: number;
  private readonly states = new Map<string, ChannelState>();
  private readonly timer: NodeJS.Timeout;
  // nextSeq is derived from the index, which can lag the files until recover() repairs it.
  private recovered = false;
  /** Last background flush failure; cleared by the next successful tick. */
  lastFlushError: Error | undefined;

  constructor(db: DatabaseSync, root: string, options: StreamLogOptions = {}) {
    this.db = db;
    this.orm = orm(db);
    this.hot = prepareHotQueries(this.orm);
    this.root = root;
    this.segmentBytes = options.segmentBytes ?? 64 * MIB;
    this.backlogLimitBytes = options.backlogLimitBytes ?? 256 * MIB;
    this.retentionMs = options.retentionMs ?? 7 * DAY_MS;
    mkdirSync(root, { recursive: true, mode: DIR_MODE });
    // unref: the flush timer must never keep the process (or a test run) alive.
    this.timer = setInterval(() => this.backgroundFlush(), options.flushIntervalMs ?? 200);
    this.timer.unref();
  }

  append(channel: string, data: string, kind?: string): { seq: number; ts: number } {
    assertChannel(channel);
    if (!this.recovered) throw new Error("StreamLog.recover() must run before append()");
    const state = this.stateOf(channel);
    const seq = state.nextSeq;
    const ts = Date.now();
    const line = `${JSON.stringify({ seq, ts, data, ...(kind === undefined ? {} : { kind }) })}\n`;
    const length = Buffer.byteLength(line, "utf8");
    const mustRoll = state.segment === undefined || (state.segmentSize > 0 && state.segmentSize + length > this.segmentBytes);
    if (mustRoll) this.openSegment(channel, state, seq);
    else if (state.fd === undefined) this.openSegment(channel, state, undefined);
    const offset = state.segmentSize;
    writeSync(state.fd as number, line);
    // Advance in-memory state right after the file write: the line is on disk even if the index
    // insert below fails, and reusing its seq would corrupt the log. recover() fills the index.
    state.segmentSize += length;
    state.nextSeq = seq + 1;
    this.writeIndex(channel, { seq, segment: state.segment as string, offset, length, ts, kind: kind ?? null });
    return { seq, ts };
  }

  flush(): void {
    let firstError: Error | undefined;
    // One broken channel must not stop the others from being synced.
    for (const [channel, state] of this.states) {
      if (state.fd === undefined) continue;
      try {
        fsyncSync(state.fd);
      } catch (error) {
        firstError ??= new Error(`fsync failed for channel ${channel}`, { cause: error });
      }
    }
    if (firstError) throw firstError;
  }

  // A throw out of a timer callback is an uncaughtException that would kill the daemon, so the
  // failure is recorded (and audited once per failure streak) instead.
  private backgroundFlush(): void {
    try {
      this.flush();
      this.lastFlushError = undefined;
    } catch (error) {
      const firstOfStreak = this.lastFlushError === undefined;
      this.lastFlushError = error instanceof Error ? error : new Error(String(error));
      if (firstOfStreak) this.auditFlushFailure(this.lastFlushError);
    }
  }

  private auditFlushFailure(error: Error): void {
    try {
      appendAudit(this.db, "stream.flush_failed", { message: error.message });
    } catch (auditError) {
      this.lastFlushError = new Error(`${error.message}; audit also failed`, { cause: auditError });
    }
  }

  close(): void {
    clearInterval(this.timer);
    if (this.states.size === 0) return;
    try {
      this.flush();
    } finally {
      for (const channel of this.states.keys()) this.dropState(channel);
    }
  }

  ack(channel: string, seq: number): void {
    assertChannel(channel);
    const result = this.orm
      .update(streamCursor)
      .set({ ackedSeq: sql`MAX(${streamCursor.ackedSeq}, ${seq})`, updatedAt: new Date().toISOString() })
      .where(eq(streamCursor.channel, channel))
      .run();
    if (result.changes === 0) throw new Error(`ack on unknown channel ${channel}`);
  }

  end(channel: string): void {
    assertChannel(channel);
    const at = new Date().toISOString();
    const result = this.orm
      .update(streamCursor)
      .set({ state: STATE_ENDED, endedAt: at, updatedAt: at })
      .where(eq(streamCursor.channel, channel))
      .run();
    if (result.changes === 0) throw new Error(`end on unknown channel ${channel}`);
  }

  async *read(channel: string, afterSeq: number): AsyncGenerator<StreamRecord> {
    assertChannel(channel);
    let expected = afterSeq + 1;
    let openFd: number | undefined;
    let openSegment: string | undefined;
    try {
      for (;;) {
        const rows = this.hot.nextBatch.all({ channel, afterSeq: expected - 1, limit: READ_BATCH_ROWS });
        if (rows.length === 0) return;
        for (const run of contiguousRuns(rows)) {
          // The index must be gapless from the start; a missing seq (unwritten or unindexed after a crash) ends the stream.
          if (run[0]!.seq !== expected) return;
          if (run[0]!.segment !== openSegment) {
            if (openFd !== undefined) closeSync(openFd);
            openFd = openSync(join(this.root, channel, run[0]!.segment), "r");
            openSegment = run[0]!.segment;
          }
          const start = run[0]!.offset;
          const last = run.at(-1)!;
          const buffer = Buffer.alloc(last.offset + last.length - start);
          readSync(openFd as number, buffer, 0, buffer.length, start);
          for (const row of run) {
            const lineEnd = row.offset - start + row.length - 1;
            const record = parseLine(buffer.subarray(row.offset - start, lineEnd), `${channel}/${row.segment}@${row.offset}`);
            if (record.seq !== expected) {
              throw new Error(`stream ${channel} seq mismatch: index says ${expected}, file has ${record.seq}`);
            }
            yield record;
            expected += 1;
          }
        }
        if (rows.length < READ_BATCH_ROWS) return;
      }
    } finally {
      if (openFd !== undefined) closeSync(openFd);
    }
  }

  maxSeq(channel: string): number {
    const row = this.orm.select({ maxSeq: max(streamIndex.seq) }).from(streamIndex).where(eq(streamIndex.channel, channel)).get();
    return row?.maxSeq ?? 0;
  }

  channels(): string[] {
    const rows = this.orm.select({ channel: streamCursor.channel }).from(streamCursor).orderBy(asc(streamCursor.channel)).all();
    return rows.map((row) => row.channel);
  }

  backlogBytes(channel: string): number {
    const row = this.orm
      .select({ total: sql<number>`COALESCE(${sum(streamIndex.length)}, 0)` })
      .from(streamIndex)
      .leftJoin(streamCursor, eq(streamCursor.channel, streamIndex.channel))
      .where(and(eq(streamIndex.channel, channel), gt(streamIndex.seq, sql`COALESCE(${streamCursor.ackedSeq}, 0)`)))
      .get();
    return Number(row?.total ?? 0);
  }

  overBacklog(channel: string): boolean {
    return this.backlogBytes(channel) > this.backlogLimitBytes;
  }

  /** Reconcile every channel on disk (and in the cursor table) with its index; files win. */
  recover(): void {
    const names = new Set<string>(this.channels());
    for (const entry of readdirSync(this.root, { withFileTypes: true })) {
      if (entry.isDirectory() && CHANNEL_PATTERN.test(entry.name)) names.add(entry.name);
    }
    for (const channel of names) this.recoverChannel(channel);
    this.recovered = true;
  }

  rebuildIndex(channel: string): void {
    assertChannel(channel);
    this.dropState(channel);
    const entries = this.scanChannel(channel, false);
    this.inTransaction(() => {
      this.orm.delete(streamIndex).where(eq(streamIndex.channel, channel)).run();
      for (const entry of entries) this.insertIndexRow(channel, entry);
      this.ensureCursor(channel);
    });
  }

  /** Delete channels that are ended, fully acked and older than the retention window. Returns purged names. */
  purge(now: number): string[] {
    const cutoff = now - this.retentionMs;
    const rows = this.orm
      .select({ channel: streamCursor.channel, ackedSeq: streamCursor.ackedSeq, endedAt: streamCursor.endedAt })
      .from(streamCursor)
      .where(and(eq(streamCursor.state, STATE_ENDED), isNotNull(streamCursor.endedAt)))
      .all();
    const purged: string[] = [];
    for (const row of rows) {
      if (Date.parse(row.endedAt ?? "") >= cutoff || row.ackedSeq < this.maxSeq(row.channel)) continue;
      this.dropState(row.channel);
      rmSync(join(this.root, row.channel), { recursive: true, force: true });
      this.inTransaction(() => {
        this.orm.delete(streamIndex).where(eq(streamIndex.channel, row.channel)).run();
        this.orm.delete(streamCursor).where(eq(streamCursor.channel, row.channel)).run();
      });
      purged.push(row.channel);
    }
    return purged;
  }

  private channelDir(channel: string): string {
    const dir = join(this.root, channel);
    if (!existsSync(dir)) {
      mkdirSync(dir, { recursive: true, mode: DIR_MODE });
      chmodSync(dir, DIR_MODE);
    }
    return dir;
  }

  private segmentNames(channel: string): string[] {
    const dir = join(this.root, channel);
    if (!existsSync(dir)) return [];
    // Zero-padded names make lexicographic order equal seq order.
    return readdirSync(dir).filter((name) => name.endsWith(SEGMENT_SUFFIX)).sort();
  }

  private stateOf(channel: string): ChannelState {
    const cached = this.states.get(channel);
    if (cached) return cached;
    const last = this.segmentNames(channel).at(-1);
    const state: ChannelState = {
      nextSeq: this.maxSeq(channel) + 1,
      segment: last,
      segmentSize: last ? statSync(join(this.root, channel, last)).size : 0,
      fd: undefined,
    };
    this.states.set(channel, state);
    return state;
  }

  private openSegment(channel: string, state: ChannelState, startSeq: number | undefined): void {
    this.closeSegment(state);
    // startSeq set => roll into a new segment; undefined => reopen the existing last one after a restart.
    if (startSeq !== undefined) {
      state.segment = toSegmentName(startSeq);
      state.segmentSize = 0;
    }
    const path = join(this.channelDir(channel), state.segment as string);
    state.fd = openSync(path, "a", FILE_MODE);
    chmodSync(path, FILE_MODE);
  }

  // Sync before closing so a rolled segment is durable even if it never gets another tick, and
  // clear fd first so a failure here cannot leave a stale descriptor behind.
  private closeSegment(state: ChannelState): void {
    const fd = state.fd;
    if (fd === undefined) return;
    state.fd = undefined;
    try {
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
  }

  private dropState(channel: string): void {
    const state = this.states.get(channel);
    this.states.delete(channel);
    if (state) this.closeSegment(state);
  }

  private inTransaction(work: () => void): void {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      work();
      this.db.exec("COMMIT");
    } catch (error) {
      try {
        this.db.exec("ROLLBACK");
      } catch (rollbackError) {
        throw new Error("rollback failed after stream index error", { cause: rollbackError });
      }
      throw error;
    }
  }

  private writeIndex(channel: string, entry: IndexRow): void {
    this.inTransaction(() => {
      this.insertIndexRow(channel, entry);
      this.ensureCursor(channel);
    });
  }

  private insertIndexRow(channel: string, entry: IndexRow): void {
    this.hot.insertIndex.run({ channel, ...entry });
  }

  private ensureCursor(channel: string): void {
    this.hot.ensureCursor.run({ channel, updatedAt: new Date().toISOString() });
  }

  /** Parse every segment of a channel into index rows; optionally truncating a torn last line. */
  private scanChannel(channel: string, truncatePartial: boolean): IndexRow[] {
    const entries: IndexRow[] = [];
    for (const segment of this.segmentNames(channel)) {
      const path = join(this.root, channel, segment);
      const content = readFileSync(path);
      let lineStart = 0;
      for (let cursor = content.indexOf(NEWLINE); cursor !== -1; cursor = content.indexOf(NEWLINE, lineStart)) {
        const line = content.subarray(lineStart, cursor);
        const record = parseLine(line, `${channel}/${segment}@${lineStart}`);
        entries.push({
          seq: record.seq,
          segment,
          offset: lineStart,
          length: cursor + 1 - lineStart,
          ts: record.ts,
          kind: record.kind ?? null,
        });
        lineStart = cursor + 1;
      }
      if (lineStart < content.length && truncatePartial) {
        const fd = openSync(path, "r+");
        try {
          ftruncateSync(fd, lineStart);
        } finally {
          closeSync(fd);
        }
        appendAudit(this.db, "stream.truncate_partial", { channel, segment, keptBytes: lineStart, droppedBytes: content.length - lineStart });
      }
    }
    return entries;
  }

  private recoverChannel(channel: string): void {
    this.dropState(channel);
    const entries = this.scanChannel(channel, true);
    const existing = new Map<number, IndexRow>();
    const rows: IndexRow[] = this.orm
      .select({
        seq: streamIndex.seq,
        segment: streamIndex.segment,
        offset: streamIndex.offset,
        length: streamIndex.length,
        ts: streamIndex.ts,
        kind: streamIndex.kind,
      })
      .from(streamIndex)
      .where(eq(streamIndex.channel, channel))
      .all();
    for (const row of rows) existing.set(row.seq, row);
    const onDisk = new Set<number>();
    this.inTransaction(() => {
      for (const entry of entries) {
        onDisk.add(entry.seq);
        const known = existing.get(entry.seq);
        const same = known !== undefined && known.segment === entry.segment && known.offset === entry.offset && known.length === entry.length;
        if (!same || known.kind !== entry.kind) this.insertIndexRow(channel, entry);
      }
      const orphans = rows.filter((row) => !onDisk.has(row.seq)).map((row) => row.seq);
      if (orphans.length > 0) {
        // One reused statement per row: a bulk IN (...) could exceed SQLite's bound-variable limit.
        const remove = this.orm
          .delete(streamIndex)
          .where(and(eq(streamIndex.channel, sql.placeholder("channel")), eq(streamIndex.seq, sql.placeholder("seq"))))
          .prepare();
        for (const seq of orphans) remove.run({ channel, seq });
        appendAudit(this.db, "stream.index_orphan", { channel, count: orphans.length, firstSeq: orphans[0], lastSeq: orphans.at(-1) });
      }
      if (entries.length > 0 || rows.length > 0) this.ensureCursor(channel);
    });
  }
}
