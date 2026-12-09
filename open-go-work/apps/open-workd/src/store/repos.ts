import type { DatabaseSync } from "node:sqlite";
import { asc, desc, eq, inArray, sql } from "drizzle-orm";
import { orm } from "./orm.ts";
import { assessment, auditLog, commandReceipt, kv, streamCursor, streamIndex } from "./schema.ts";

function parseJson(raw: string, context: string): unknown {
  try {
    return JSON.parse(raw);
  } catch (error) {
    throw new Error(`corrupt JSON in ${context}`, { cause: error });
  }
}

const now = (): string => new Date().toISOString();

export function getKv(db: DatabaseSync, key: string): string | undefined {
  return orm(db).select({ value: kv.value }).from(kv).where(eq(kv.key, key)).get()?.value;
}

export function setKv(db: DatabaseSync, key: string, value: string): void {
  const updatedAt = now();
  orm(db)
    .insert(kv)
    .values({ key, value, updatedAt })
    .onConflictDoUpdate({ target: kv.key, set: { value, updatedAt } })
    .run();
}

export function deleteKv(db: DatabaseSync, keys: readonly string[]): void {
  if (keys.length === 0) return;
  orm(db).delete(kv).where(inArray(kv.key, [...keys])).run();
}

/** Sets and removes kv rows in one transaction: callers whose rows must change together (identity commit). */
export function updateKvAtomically(db: DatabaseSync, set: Readonly<Record<string, string>>, remove: readonly string[]): void {
  const updatedAt = now();
  orm(db).transaction((tx) => {
    for (const [key, value] of Object.entries(set)) {
      tx.insert(kv).values({ key, value, updatedAt }).onConflictDoUpdate({ target: kv.key, set: { value, updatedAt } }).run();
    }
    if (remove.length > 0) tx.delete(kv).where(inArray(kv.key, [...remove])).run();
  });
}

export interface Receipt {
  requestId: string;
  method: string;
  resultJson: string;
}

export function getReceipt(db: DatabaseSync, requestId: string): Receipt | undefined {
  return orm(db)
    .select({ requestId: commandReceipt.requestId, method: commandReceipt.method, resultJson: commandReceipt.resultJson })
    .from(commandReceipt)
    .where(eq(commandReceipt.requestId, requestId))
    .get();
}

// First write wins: replaying a request must return the original result, never overwrite it.
export function putReceipt(db: DatabaseSync, receipt: Receipt): void {
  orm(db)
    .insert(commandReceipt)
    .values({ ...receipt, createdAt: now() })
    .onConflictDoNothing()
    .run();
}

export interface AuditEntry {
  id: number;
  at: string;
  action: string;
  detail: unknown;
}

export function appendAudit(db: DatabaseSync, action: string, detail: unknown): number {
  const result = orm(db).insert(auditLog).values({ at: now(), action, detailJson: JSON.stringify(detail) }).run();
  return Number(result.lastInsertRowid);
}

export function listUnreportedAudit(db: DatabaseSync, limit = 500): AuditEntry[] {
  const rows = orm(db)
    .select({ id: auditLog.id, at: auditLog.at, action: auditLog.action, detailJson: auditLog.detailJson })
    .from(auditLog)
    .where(eq(auditLog.reported, 0))
    .orderBy(asc(auditLog.id))
    .limit(limit)
    .all();
  return rows.map((row) => ({ id: row.id, at: row.at, action: row.action, detail: parseJson(row.detailJson, `audit_log.detail_json id=${row.id}`) }));
}

export function markAuditReported(db: DatabaseSync, ids: number[]): void {
  if (ids.length === 0) return;
  orm(db).update(auditLog).set({ reported: 1 }).where(inArray(auditLog.id, ids)).run();
}

export interface AssessmentRecord {
  checkedAt: string;
  verdict: string;
  items: unknown;
}

export function saveAssessment(db: DatabaseSync, verdict: string, items: unknown): void {
  orm(db).insert(assessment).values({ checkedAt: now(), verdict, itemsJson: JSON.stringify(items) }).run();
}

export function latestAssessment(db: DatabaseSync): AssessmentRecord | undefined {
  const row = orm(db)
    .select({ checkedAt: assessment.checkedAt, verdict: assessment.verdict, itemsJson: assessment.itemsJson })
    .from(assessment)
    .orderBy(desc(assessment.id))
    .limit(1)
    .get();
  return row && { checkedAt: row.checkedAt, verdict: row.verdict, items: parseJson(row.itemsJson, "assessment.items_json latest") };
}

export interface ChannelCursor {
  channel: string;
  maxSeq: number;
  ackedSeq: number;
}

export function listChannelCursors(db: DatabaseSync): ChannelCursor[] {
  const maxSeq = sql<number>`COALESCE((SELECT MAX(${streamIndex.seq}) FROM ${streamIndex} WHERE ${streamIndex.channel} = ${streamCursor.channel}), 0)`;
  return orm(db)
    .select({ channel: streamCursor.channel, maxSeq, ackedSeq: streamCursor.ackedSeq })
    .from(streamCursor)
    .orderBy(asc(streamCursor.channel))
    .all();
}
