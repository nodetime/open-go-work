import { chmodSync, closeSync, openSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

const DB_FILE_MODE = 0o600;
const BUSY_TIMEOUT_MS = 5000;

export interface Migration {
  version: number;
  sql: string;
}

// Append-only: never edit a shipped entry; schema changes are additive new versions.
export const MIGRATIONS: readonly Migration[] = [
  {
    version: 1,
    sql: `
CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE command_receipt(request_id TEXT PRIMARY KEY, method TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL, detail_json TEXT NOT NULL, reported INTEGER NOT NULL DEFAULT 0);
CREATE TABLE assessment(id INTEGER PRIMARY KEY AUTOINCREMENT, checked_at TEXT NOT NULL, verdict TEXT NOT NULL, items_json TEXT NOT NULL);
CREATE TABLE stream_index(channel TEXT NOT NULL, seq INTEGER NOT NULL, segment TEXT NOT NULL, offset INTEGER NOT NULL, length INTEGER NOT NULL, ts INTEGER NOT NULL, kind TEXT, PRIMARY KEY(channel, seq));
CREATE TABLE stream_cursor(channel TEXT PRIMARY KEY, acked_seq INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, ended_at TEXT, updated_at TEXT NOT NULL);
CREATE TABLE deployment(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, revision TEXT NOT NULL, image_ref TEXT NOT NULL, compose_hash TEXT NOT NULL, state TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, result_json TEXT);
CREATE TABLE upgrade_history(id INTEGER PRIMARY KEY AUTOINCREMENT, from_version TEXT NOT NULL, to_version TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, at TEXT NOT NULL);
`,
  },
];

function ensureFileMode(path: string): void {
  // Create first with the right mode so the file is never briefly world-readable.
  closeSync(openSync(path, "a", DB_FILE_MODE));
  chmodSync(path, DB_FILE_MODE);
}

export function migrate(db: DatabaseSync, migrations: Iterable<Migration>): void {
  db.exec("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT)");
  for (const migration of migrations) {
    // IMMEDIATE takes the write lock up front; the re-check inside it closes the race where
    // another process (main + host) applied this version after we looked.
    db.exec("BEGIN IMMEDIATE");
    try {
      const done = db.prepare("SELECT 1 FROM schema_migrations WHERE version = ?").get(migration.version);
      if (!done) {
        db.exec(migration.sql);
        db.prepare("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)").run(
          migration.version,
          new Date().toISOString(),
        );
      }
      db.exec("COMMIT");
    } catch (error) {
      throw new Error(`migration v${migration.version} failed${rollbackNote(db)}`, { cause: error });
    }
  }
}

// A failing ROLLBACK must not mask the original error; report it as context instead.
function rollbackNote(db: DatabaseSync): string {
  try {
    db.exec("ROLLBACK");
    return "";
  } catch (rollbackError) {
    return ` (rollback also failed: ${rollbackError instanceof Error ? rollbackError.message : String(rollbackError)})`;
  }
}

export function openDatabase(path: string): DatabaseSync {
  ensureFileMode(path);
  const db = new DatabaseSync(path);
  db.exec(`PRAGMA busy_timeout=${BUSY_TIMEOUT_MS}`);
  db.exec("PRAGMA journal_mode=WAL");
  db.exec("PRAGMA foreign_keys=ON");
  migrate(db, MIGRATIONS);
  // WAL/SHM sidecars inherit the main file mode in SQLite, but enforce again after WAL creation.
  chmodSync(path, DB_FILE_MODE);
  return db;
}
