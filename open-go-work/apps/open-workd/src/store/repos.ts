import type { DatabaseSync } from "node:sqlite";

function parseJson(raw: string, context: string): unknown {
  try {
    return JSON.parse(raw);
  } catch (error) {
    throw new Error(`corrupt JSON in ${context}`, { cause: error });
  }
}

const now = (): string => new Date().toISOString();

export function getKv(db: DatabaseSync, key: string): string | undefined {
  const row = db.prepare("SELECT value FROM kv WHERE key = ?").get(key) as { value: string } | undefined;
  return row?.value;
}

export function setKv(db: DatabaseSync, key: string, value: string): void {
  db.prepare(
    "INSERT INTO kv(key, value, updated_at) VALUES (?, ?, ?) " +
      "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
  ).run(key, value, now());
}

export interface Receipt {
  requestId: string;
  method: string;
  resultJson: string;
}

export function getReceipt(db: DatabaseSync, requestId: string): Receipt | undefined {
  const row = db
    .prepare("SELECT request_id, method, result_json FROM command_receipt WHERE request_id = ?")
    .get(requestId) as { request_id: string; method: string; result_json: string } | undefined;
  return row && { requestId: row.request_id, method: row.method, resultJson: row.result_json };
}

// First write wins: replaying a request must return the original result, never overwrite it.
export function putReceipt(db: DatabaseSync, receipt: Receipt): void {
  db.prepare(
    "INSERT OR IGNORE INTO command_receipt(request_id, method, result_json, created_at) VALUES (?, ?, ?, ?)",
  ).run(receipt.requestId, receipt.method, receipt.resultJson, now());
}

export interface AuditEntry {
  id: number;
  at: string;
  action: string;
  detail: unknown;
}

export function appendAudit(db: DatabaseSync, action: string, detail: unknown): number {
  const result = db
    .prepare("INSERT INTO audit_log(at, action, detail_json) VALUES (?, ?, ?)")
    .run(now(), action, JSON.stringify(detail));
  return Number(result.lastInsertRowid);
}

export function listUnreportedAudit(db: DatabaseSync, limit = 500): AuditEntry[] {
  const rows = db
    .prepare("SELECT id, at, action, detail_json FROM audit_log WHERE reported = 0 ORDER BY id LIMIT ?")
    .all(limit) as { id: number; at: string; action: string; detail_json: string }[];
  return rows.map((row) => ({ id: row.id, at: row.at, action: row.action, detail: parseJson(row.detail_json, `audit_log.detail_json id=${row.id}`) }));
}

export function markAuditReported(db: DatabaseSync, ids: number[]): void {
  if (ids.length === 0) return;
  const placeholders = ids.map(() => "?").join(",");
  db.prepare(`UPDATE audit_log SET reported = 1 WHERE id IN (${placeholders})`).run(...ids);
}

export interface AssessmentRecord {
  checkedAt: string;
  verdict: string;
  items: unknown;
}

export function saveAssessment(db: DatabaseSync, verdict: string, items: unknown): void {
  db.prepare("INSERT INTO assessment(checked_at, verdict, items_json) VALUES (?, ?, ?)").run(
    now(),
    verdict,
    JSON.stringify(items),
  );
}

export function latestAssessment(db: DatabaseSync): AssessmentRecord | undefined {
  const row = db
    .prepare("SELECT checked_at, verdict, items_json FROM assessment ORDER BY id DESC LIMIT 1")
    .get() as { checked_at: string; verdict: string; items_json: string } | undefined;
  return row && { checkedAt: row.checked_at, verdict: row.verdict, items: parseJson(row.items_json, "assessment.items_json latest") };
}

export interface ChannelCursor {
  channel: string;
  maxSeq: number;
  ackedSeq: number;
}

export function listChannelCursors(db: DatabaseSync): ChannelCursor[] {
  const rows = db
    .prepare(
      "SELECT c.channel AS channel, c.acked_seq AS acked_seq, " +
        "COALESCE((SELECT MAX(i.seq) FROM stream_index i WHERE i.channel = c.channel), 0) AS max_seq " +
        "FROM stream_cursor c ORDER BY c.channel",
    )
    .all() as { channel: string; acked_seq: number; max_seq: number }[];
  return rows.map((row) => ({ channel: row.channel, maxSeq: row.max_seq, ackedSeq: row.acked_seq }));
}
