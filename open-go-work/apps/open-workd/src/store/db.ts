import { chmodSync, closeSync, openSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { appMigrations, prepareSchema, type Migration } from "./migrate.ts";

const DB_FILE_MODE = 0o600;
const BUSY_TIMEOUT_MS = 5000;

export interface OpenDatabaseOptions {
  /** Default true. false: only verify the schema is compatible (for secondary processes such as the host). */
  migrate?: boolean;
  /** Defaults to the program's own drizzle/ migrations; tests pass fixture sets. */
  migrations?: readonly Migration[];
}

function ensureFileMode(path: string): void {
  // Create first with the right mode so the file is never briefly world-readable.
  closeSync(openSync(path, "a", DB_FILE_MODE));
  chmodSync(path, DB_FILE_MODE);
}

export function openDatabase(path: string, options: OpenDatabaseOptions = {}): DatabaseSync {
  ensureFileMode(path);
  const db = new DatabaseSync(path);
  try {
    db.exec(`PRAGMA busy_timeout=${BUSY_TIMEOUT_MS}`);
    db.exec("PRAGMA journal_mode=WAL");
    db.exec("PRAGMA foreign_keys=ON");
    prepareSchema(db, { dbPath: path, migrations: options.migrations ?? appMigrations(), migrate: options.migrate ?? true });
    // WAL/SHM sidecars inherit the main file mode in SQLite, but enforce again after WAL creation.
    chmodSync(path, DB_FILE_MODE);
  } catch (error) {
    // The caller never receives the handle, so close it here; the open failure stays the reported error.
    try {
      db.close();
    } catch (closeError) {
      throw new Error(`closing the database also failed: ${closeError instanceof Error ? closeError.message : String(closeError)}`, {
        cause: error,
      });
    }
    throw error;
  }
  return db;
}
