import { chmodSync, closeSync, existsSync, mkdirSync, openSync, readdirSync, renameSync, rmSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import type { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { eq } from "drizzle-orm";
import { readMigrationFiles, type MigrationMeta } from "drizzle-orm/migrator";
import { MIGRATION_MANIFEST } from "./migration-manifest.ts";
import { orm } from "./orm.ts";
import { schemaMeta } from "./schema.ts";

/*
 * Why not drizzle's own migrate() (drizzle-orm/node-sqlite/migrator -> migrateSync, checked in 1.0.0-rc.5):
 * - it reads the applied rows before a plain deferred BEGIN and never re-checks, so main + host opening a
 *   fresh DB at once can both apply the same migration;
 * - it runs every pending migration in ONE transaction, where the PRAGMA foreign_keys=OFF that drizzle-kit
 *   emits around table rebuilds is a no-op (a rebuilt parent table would cascade/fail on its children);
 * - it has no write floor (old program writing a contracted schema) and no pre-migration backup.
 * Everything else stays drizzle's: files are loaded with drizzle's readMigrationFiles and applied migrations
 * are recorded in __drizzle_migrations with the same layout and row values migrateSync writes, so
 * drizzle-kit tooling recognises the DB and the stock migrator could take over again later.
 * Do not swap this for drizzle's migrate() without covering the points above.
 */

export const APP_MIGRATIONS_DIR = fileURLToPath(new URL("../../drizzle/", import.meta.url));
/** Schema version this program is built for: the 1-based position of its last migration. */
export const APP_SCHEMA_VERSION = MIGRATION_MANIFEST.length;
/** CLI exit code when the DB schema is refused (contracted by a newer program, or an unshipped legacy layout). */
export const EXIT_SCHEMA_REFUSED = 6;
/** Table of the pre-Drizzle hand-written migrator; that layout never shipped, so it is refused, not adopted. */
const LEGACY_MIGRATIONS_TABLE = "schema_migrations";

/** Drizzle's default migrations table; layout below is copied from migrateSync. */
const MIGRATIONS_TABLE = "__drizzle_migrations";
const CREATE_MIGRATIONS_TABLE = `CREATE TABLE IF NOT EXISTS "${MIGRATIONS_TABLE}" (
  id INTEGER PRIMARY KEY,
  hash text NOT NULL,
  created_at numeric,
  name text,
  applied_at TEXT
)`;
const META_TABLE = "schema_meta";
const KEY_WRITE_FLOOR = "write_floor";
const BACKUP_DIRNAME = "backups";
const BACKUP_DIR_MODE = 0o700;
const BACKUP_FILE_MODE = 0o600;
const BACKUPS_KEPT = 3;
const BACKUP_SUFFIX = ".bak";
// Not matched by BACKUP_STAMP: an unfinished snapshot never counts toward retention.
const BACKUP_PARTIAL_SUFFIX = ".partial";
const BACKUP_STAMP = /^\d+-\d+\.(\d{8}T\d{9}Z)\.bak$/;

export interface MigrationManifestEntry {
  /** drizzle-kit migration folder name. */
  tag: string;
  destructive: boolean;
  writeFloor: number;
}

/** drizzle's MigrationMeta (sql chunks, hash, folderMillis, name) plus our manifest data. */
export interface Migration extends MigrationMeta {
  /** 1-based position in the ordered migration list. */
  version: number;
  destructive: boolean;
  writeFloor: number;
}

/**
 * version: number of rows in __drizzle_migrations (migrations are append-only, so the count is the
 * position of the last applied one; one source of truth instead of a second counter).
 * writeFloor: schema_meta.write_floor, 0 when never raised.
 */
export interface SchemaState {
  version: number;
  writeFloor: number;
}

/** The DB cannot be used by this program; needs operator action, reported with exit code 6. */
export class SchemaRefusedError extends Error {}

export class SchemaTooNewError extends SchemaRefusedError {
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

export class LegacyDatabaseError extends SchemaRefusedError {
  constructor(dbPath: string) {
    super(`检测到旧开发版节点库(schema_migrations),该格式未发布不做迁移;请删除 ${dbPath} 后重新执行 open-workd enroll`);
    this.name = "LegacyDatabaseError";
  }
}

export function loadMigrations(dir: string, manifest: readonly MigrationManifestEntry[]): Migration[] {
  const metas = readMigrationFiles({ migrationsFolder: dir });
  const names = metas.map((meta) => meta.name);
  const registered = manifest.map((entry) => entry.tag);
  if (names.join("\n") !== registered.join("\n")) {
    throw new Error(`migration manifest out of sync with ${dir}: folders [${names.join(", ")}], manifest [${registered.join(", ")}]`);
  }
  return metas.map((meta, index) => {
    const entry = manifest[index]!;
    return { ...meta, version: index + 1, destructive: entry.destructive, writeFloor: entry.writeFloor };
  });
}

let appMigrationsCache: readonly Migration[] | undefined;

export function appMigrations(): readonly Migration[] {
  appMigrationsCache ??= loadMigrations(APP_MIGRATIONS_DIR, MIGRATION_MANIFEST);
  return appMigrationsCache;
}

function tableExists(db: DatabaseSync, name: string): boolean {
  return db.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?").get(name) !== undefined;
}

function readWriteFloor(db: DatabaseSync): number {
  if (!tableExists(db, META_TABLE)) return 0;
  const raw = orm(db).select({ value: schemaMeta.value }).from(schemaMeta).where(eq(schemaMeta.key, KEY_WRITE_FLOOR)).get()?.value;
  if (raw === undefined) return 0;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 0) throw new Error(`corrupt ${META_TABLE}.${KEY_WRITE_FLOOR}: ${JSON.stringify(raw)}`);
  return value;
}

/** Absent tables mean nothing was applied yet. */
export function readSchemaState(db: DatabaseSync): SchemaState {
  const version = tableExists(db, MIGRATIONS_TABLE)
    ? (db.prepare(`SELECT COUNT(*) AS applied FROM "${MIGRATIONS_TABLE}"`).get() as { applied: number }).applied
    : 0;
  return { version, writeFloor: readWriteFloor(db) };
}

function writeFloorValue(db: DatabaseSync, writeFloor: number): void {
  const value = String(writeFloor);
  orm(db).insert(schemaMeta).values({ key: KEY_WRITE_FLOOR, value }).onConflictDoUpdate({ target: schemaMeta.key, set: { value } }).run();
}

/** Same row values as drizzle's migrateSync: hash, folderMillis as created_at, name, applied_at. */
function recordApplied(db: DatabaseSync, migration: Migration): void {
  db.prepare(`INSERT INTO "${MIGRATIONS_TABLE}" ("hash", "created_at", "name", "applied_at") VALUES (?, ?, ?, ?)`).run(
    migration.hash,
    migration.folderMillis,
    migration.name,
    new Date().toISOString(),
  );
}

/** Applied by another process meanwhile? Matched by name like drizzle; a different hash means a shipped migration was edited. */
function alreadyApplied(db: DatabaseSync, migration: Migration): boolean {
  const row = db.prepare(`SELECT hash FROM "${MIGRATIONS_TABLE}" WHERE name = ?`).get(migration.name) as { hash: string } | undefined;
  if (row && row.hash !== migration.hash) {
    throw new Error(`migration ${migration.name} was applied with a different hash; shipped migrations must not be edited`);
  }
  return row !== undefined;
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
  // process (main + host) applied this migration after we looked.
  db.exec("BEGIN IMMEDIATE");
  try {
    // Checked under the lock before anything is created: re-running the baseline would fail half way.
    if (tableExists(db, LEGACY_MIGRATIONS_TABLE) && !tableExists(db, MIGRATIONS_TABLE)) {
      throw new LegacyDatabaseError(db.location() ?? ":memory:");
    }
    db.exec(CREATE_MIGRATIONS_TABLE);
    if (!alreadyApplied(db, migration)) {
      const { version, writeFloor } = readSchemaState(db);
      if (version !== migration.version - 1) {
        throw new Error(`schema version ${version} is not directly below ${migration.version}`);
      }
      for (const statement of migration.sql) if (statement.trim().length > 0) db.exec(statement);
      assertNoForeignKeyViolations(db);
      recordApplied(db, migration);
      if (migration.destructive && migration.writeFloor > writeFloor) writeFloorValue(db, migration.writeFloor);
    }
    db.exec("COMMIT");
  } catch (error) {
    const note = rollbackNote(db);
    // Refusals keep their type so the CLI can map them to exit code 6.
    if (error instanceof SchemaRefusedError && note === "") throw error;
    throw new Error(`migration ${migration.version} (${migration.name}) failed${note}`, { cause: error });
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
  while (existsSync(target) || existsSync(`${target}${BACKUP_PARTIAL_SUFFIX}`)) {
    at += 1;
    target = join(dir, `${prefix}${fromVersion}-${toVersion}.${backupStamp(new Date(at))}${BACKUP_SUFFIX}`);
  }
  // Snapshot under a temp name and rename only once complete: a failed or interrupted VACUUM must not
  // leave a file that looks like a backup and evicts a good one from the keep-last-N window.
  const partial = `${target}${BACKUP_PARTIAL_SUFFIX}`;
  // VACUUM INTO accepts an existing empty file; creating it first means it is never world-readable.
  closeSync(openSync(partial, "wx", BACKUP_FILE_MODE));
  try {
    db.prepare("VACUUM INTO ?").run(partial);
    chmodSync(partial, BACKUP_FILE_MODE);
    renameSync(partial, target);
  } catch (error) {
    rmSync(partial, { force: true });
    throw new Error(`database backup to ${target} failed`, { cause: error });
  }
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
