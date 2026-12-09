import { chmodSync, closeSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import type { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { MIGRATION_MANIFEST } from "./migration-manifest.ts";
import { orm } from "./orm.ts";
import { schemaMeta } from "./schema.ts";

/**
 * Own migrator instead of drizzle's: it must enforce the write floor, back up before destructive
 * migrations, keep foreign keys off across table rebuilds, and re-check inside BEGIN IMMEDIATE so
 * two processes opening a fresh DB apply each migration once.
 */

export const APP_MIGRATIONS_DIR = fileURLToPath(new URL("../../drizzle/", import.meta.url));
/** Schema version this program is built for: the 1-based position of its last migration. */
export const APP_SCHEMA_VERSION = MIGRATION_MANIFEST.length;
/** CLI exit code when the DB was contracted by a newer program than this one. */
export const EXIT_SCHEMA_TOO_NEW = 6;

const MIGRATION_FILE = "migration.sql";
const STATEMENT_BREAKPOINT = "--> statement-breakpoint";
const META_TABLE = "schema_meta";
const KEY_SCHEMA_VERSION = "schema_version";
const KEY_WRITE_FLOOR = "write_floor";
const BACKUP_DIRNAME = "backups";
const BACKUP_DIR_MODE = 0o700;
const BACKUP_FILE_MODE = 0o600;
const BACKUPS_KEPT = 3;
const BACKUP_SUFFIX = ".bak";
const BACKUP_STAMP = /^\d+-\d+\.(\d{8}T\d{9}Z)\.bak$/;

export interface MigrationManifestEntry {
  /** drizzle-kit migration folder name. */
  tag: string;
  destructive: boolean;
  writeFloor: number;
}

export interface Migration extends MigrationManifestEntry {
  /** 1-based position in the ordered migration list; stored as schema_version once applied. */
  version: number;
  statements: readonly string[];
}

export interface SchemaState {
  version: number;
  writeFloor: number;
}

export class SchemaTooNewError extends Error {
  readonly dbVersion: number;
  readonly writeFloor: number;
  readonly appVersion: number;

  constructor(state: SchemaState, appVersion: number) {
    super(
      `节点库结构版本 ${state.version} 的写入下限为 ${state.writeFloor},当前程序只支持到 ${appVersion},` +
        "请升级 open-workd 或恢复迁移前备份",
    );
    this.name = "SchemaTooNewError";
    this.dbVersion = state.version;
    this.writeFloor = state.writeFloor;
    this.appVersion = appVersion;
  }
}

export function loadMigrations(dir: string, manifest: readonly MigrationManifestEntry[]): Migration[] {
  // Same ordering as drizzle-kit, which picks the "previous snapshot" by folder name.
  const tags = readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort((a, b) => a.localeCompare(b));
  const registered = manifest.map((entry) => entry.tag);
  if (tags.join("\n") !== registered.join("\n")) {
    throw new Error(`migration manifest out of sync with ${dir}: folders [${tags.join(", ")}], manifest [${registered.join(", ")}]`);
  }
  return manifest.map((entry, index) => {
    const sql = readFileSync(join(dir, entry.tag, MIGRATION_FILE), "utf8");
    const statements = sql.split(STATEMENT_BREAKPOINT).map((part) => part.trim()).filter((part) => part.length > 0);
    return { ...entry, version: index + 1, statements };
  });
}

let appMigrationsCache: readonly Migration[] | undefined;

export function appMigrations(): readonly Migration[] {
  appMigrationsCache ??= loadMigrations(APP_MIGRATIONS_DIR, MIGRATION_MANIFEST);
  return appMigrationsCache;
}

function parseMetaInt(raw: string | undefined, key: string): number {
  if (raw === undefined) return 0;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 0) throw new Error(`corrupt ${META_TABLE}.${key}: ${JSON.stringify(raw)}`);
  return value;
}

/** An absent schema_meta means nothing was applied yet (the baseline creates it). */
export function readSchemaState(db: DatabaseSync): SchemaState {
  const exists = db.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?").get(META_TABLE);
  if (!exists) return { version: 0, writeFloor: 0 };
  const rows = orm(db).select().from(schemaMeta).all();
  const valueOf = (key: string): string | undefined => rows.find((row) => row.key === key)?.value;
  return {
    version: parseMetaInt(valueOf(KEY_SCHEMA_VERSION), KEY_SCHEMA_VERSION),
    writeFloor: parseMetaInt(valueOf(KEY_WRITE_FLOOR), KEY_WRITE_FLOOR),
  };
}

function writeSchemaState(db: DatabaseSync, state: SchemaState): void {
  const entries = [
    { key: KEY_SCHEMA_VERSION, value: String(state.version) },
    { key: KEY_WRITE_FLOOR, value: String(state.writeFloor) },
  ];
  for (const entry of entries) {
    orm(db).insert(schemaMeta).values(entry).onConflictDoUpdate({ target: schemaMeta.key, set: { value: entry.value } }).run();
  }
}

/** A newer DB is fine as long as everything it added since our version was additive. */
function assertWritable(state: SchemaState, appVersion: number): void {
  if (state.version > appVersion && appVersion < state.writeFloor) throw new SchemaTooNewError(state, appVersion);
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

// Checked before COMMIT (SQLite's documented table-rebuild procedure) so a violating migration rolls back.
function assertNoForeignKeyViolations(db: DatabaseSync): void {
  const violations = db.prepare("PRAGMA foreign_key_check").all() as { table: string; parent: string }[];
  if (violations.length === 0) return;
  const tables = [...new Set(violations.map((row) => `${row.table} -> ${row.parent}`))].join(", ");
  throw new Error(`foreign key violation in ${tables} (${violations.length} rows)`);
}

function applyOne(db: DatabaseSync, migration: Migration): void {
  // IMMEDIATE takes the write lock up front; the re-check inside it closes the race where another
  // process (main + host) applied this version after we looked.
  db.exec("BEGIN IMMEDIATE");
  try {
    const state = readSchemaState(db);
    if (state.version < migration.version) {
      if (state.version !== migration.version - 1) {
        throw new Error(`schema version ${state.version} is not directly below ${migration.version}`);
      }
      for (const statement of migration.statements) db.exec(statement);
      assertNoForeignKeyViolations(db);
      writeSchemaState(db, {
        version: migration.version,
        writeFloor: migration.destructive ? migration.writeFloor : state.writeFloor,
      });
    }
    db.exec("COMMIT");
  } catch (error) {
    throw new Error(`migration ${migration.version} (${migration.tag}) failed${rollbackNote(db)}`, { cause: error });
  }
}

/**
 * PRAGMA foreign_keys is a no-op inside a transaction, so drizzle's rebuild SQL (DROP TABLE on a
 * referenced parent) only works if keys are switched off here, outside every migration transaction.
 */
export function applyMigrations(db: DatabaseSync, migrations: Iterable<Migration>): void {
  const { foreign_keys: previous } = db.prepare("PRAGMA foreign_keys").get() as { foreign_keys: number };
  db.exec("PRAGMA foreign_keys=OFF");
  let failure: unknown;
  try {
    for (const migration of migrations) applyOne(db, migration);
  } catch (error) {
    failure = error;
  }
  try {
    db.exec(`PRAGMA foreign_keys=${previous ? "ON" : "OFF"}`);
  } catch (restoreError) {
    if (failure === undefined) throw restoreError;
    throw new Error("restoring foreign_keys failed after a migration error", { cause: failure });
  }
  if (failure !== undefined) throw failure;
}

function backupStamp(at: Date): string {
  return at.toISOString().replace(/[-:.]/g, "");
}

/** VACUUM INTO a private snapshot under <db dir>/backups and keep only the newest few. */
export function backupDatabase(db: DatabaseSync, dbPath: string, fromVersion: number, toVersion: number): string {
  const dir = join(dirname(dbPath), BACKUP_DIRNAME);
  mkdirSync(dir, { recursive: true, mode: BACKUP_DIR_MODE });
  chmodSync(dir, BACKUP_DIR_MODE);
  const prefix = `${basename(dbPath)}.`;
  // Millisecond stamps can collide on fast repeats; step forward so names stay unique and ordered.
  let at = Date.now();
  let target = join(dir, `${prefix}${fromVersion}-${toVersion}.${backupStamp(new Date(at))}${BACKUP_SUFFIX}`);
  while (existsSync(target)) {
    at += 1;
    target = join(dir, `${prefix}${fromVersion}-${toVersion}.${backupStamp(new Date(at))}${BACKUP_SUFFIX}`);
  }
  // VACUUM INTO accepts an existing empty file; creating it first means it is never world-readable.
  closeSync(openSync(target, "wx", BACKUP_FILE_MODE));
  db.prepare("VACUUM INTO ?").run(target);
  chmodSync(target, BACKUP_FILE_MODE);
  pruneBackups(dir, prefix);
  return target;
}

function pruneBackups(dir: string, prefix: string): void {
  const stamped = readdirSync(dir)
    .filter((name) => name.startsWith(prefix))
    .map((name) => ({ name, stamp: BACKUP_STAMP.exec(name.slice(prefix.length))?.[1] }))
    .filter((entry): entry is { name: string; stamp: string } => entry.stamp !== undefined)
    .sort((a, b) => a.stamp.localeCompare(b.stamp) || a.name.localeCompare(b.name));
  for (const entry of stamped.slice(0, -BACKUPS_KEPT)) rmSync(join(dir, entry.name), { force: true });
}

export interface PrepareSchemaOptions {
  dbPath: string;
  migrations: readonly Migration[];
  /** false: compatibility check only (secondary processes such as the process host never migrate). */
  migrate: boolean;
}

export function prepareSchema(db: DatabaseSync, options: PrepareSchemaOptions): void {
  const appVersion = options.migrations.length;
  const state = readSchemaState(db);
  assertWritable(state, appVersion);
  if (state.version >= appVersion) return;
  if (!options.migrate) {
    throw new Error(`节点库结构版本 ${state.version} 低于程序结构版本 ${appVersion},需由主进程完成迁移后再打开`);
  }
  const pending = options.migrations.filter((migration) => migration.version > state.version);
  // A fresh DB has nothing worth saving; otherwise a destructive step must be recoverable.
  if (state.version > 0 && pending.some((migration) => migration.destructive)) {
    backupDatabase(db, options.dbPath, state.version, appVersion);
  }
  applyMigrations(db, pending);
}
