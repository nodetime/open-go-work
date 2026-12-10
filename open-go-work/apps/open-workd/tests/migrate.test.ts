import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readdirSync, rmSync, statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { openDatabase } from "../src/store/db.ts";
import {
  APP_SCHEMA_VERSION,
  applyMigrations,
  backupDatabase,
  LegacyDatabaseError,
  loadMigrations,
  readSchemaState,
  SchemaTooNewError,
  type Migration,
} from "../src/store/migrate.ts";
import { EVOLUTION_MANIFEST, EVOLUTION_MIGRATIONS_DIR } from "./fixtures/evolution/manifest.ts";

const BUSINESS_TABLES = [
  "kv", "command_receipt", "audit_log", "assessment",
  "stream_index", "stream_cursor", "deployment", "upgrade_history",
];
const BACKUPS_KEPT = 3;

let home: string;
let dbPath: string;
const evolution = loadMigrations(EVOLUTION_MIGRATIONS_DIR, EVOLUTION_MANIFEST);
const [baselineRelease, additiveRelease] = [evolution.slice(0, 1), evolution.slice(0, 2)];

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "open-workd-migrate-"));
  dbPath = join(home, "open-workd.db");
});
afterEach(() => {
  rmSync(home, { recursive: true, force: true });
});

function tableNames(db: DatabaseSync): string[] {
  return (db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all() as { name: string }[]).map((row) => row.name);
}

function backups(): string[] {
  const dir = join(home, "backups");
  return existsSync(dir) ? readdirSync(dir).sort() : [];
}

/** The pre-Drizzle hand-written migrator's layout (never shipped): schema_migrations at version 1 plus its tables. */
function createLegacyDatabase(): void {
  const legacy = new DatabaseSync(dbPath);
  legacy.exec("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT)");
  legacy.exec("INSERT INTO schema_migrations(version, applied_at) VALUES (1, 't')");
  legacy.exec("CREATE TABLE assessment(id INTEGER PRIMARY KEY AUTOINCREMENT, checked_at TEXT NOT NULL, verdict TEXT NOT NULL, items_json TEXT NOT NULL)");
  legacy.close();
}

function inlineMigration(
  version: number,
  name: string,
  sql: string[],
  floor: { destructive: boolean; writeFloor: number } = { destructive: false, writeFloor: 0 },
): Migration {
  return { version, name, sql, hash: `hash-${name}`, folderMillis: version, bps: true, ...floor };
}

function openFixture(migrations: readonly Migration[], migrate = true): DatabaseSync {
  return openDatabase(dbPath, { migrations, migrate });
}

/** Simulates the additive release in production: data written, then backfilled before the contract release. */
function seedThroughAdditiveRelease(): void {
  const db = openFixture(baselineRelease);
  db.exec("INSERT INTO parent(id, name, legacy) VALUES (1, 'p1', 'old'), (2, 'p2', NULL)");
  db.exec("INSERT INTO child(id, parent_id, note) VALUES (10, 1, 'c1'), (11, 2, 'c2')");
  db.close();
  const expanded = openFixture(additiveRelease);
  expanded.exec("UPDATE parent SET nickname = 'n' || id");
  expanded.close();
}

test("should create all business tables and schema_meta when a fresh database opens", () => {
  const db = openDatabase(dbPath);
  const names = tableNames(db);
  db.close();
  for (const table of [...BUSINESS_TABLES, "schema_meta"]) assert.ok(names.includes(table), table);
});

test("should record the baseline version and a zero write floor when a fresh database opens", () => {
  const db = openDatabase(dbPath);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: APP_SCHEMA_VERSION, writeFloor: 0 });
});

test("should not create the legacy schema_migrations table when a fresh database opens", () => {
  const db = openDatabase(dbPath);
  const names = tableNames(db);
  db.close();
  assert.equal(names.includes("schema_migrations"), false);
});

test("should record applied migrations with drizzle's __drizzle_migrations layout and values when migrating", () => {
  const db = openFixture(evolution);
  const columns = (db.prepare("PRAGMA table_info(__drizzle_migrations)").all() as { name: string }[]).map((row) => row.name);
  const rows = db.prepare("SELECT hash, created_at, name FROM __drizzle_migrations ORDER BY id").all();
  db.close();
  assert.deepEqual(columns, ["id", "hash", "created_at", "name", "applied_at"]);
  assert.deepEqual(
    rows.map((row) => ({ ...row })),
    evolution.map((migration) => ({ hash: migration.hash, created_at: migration.folderMillis, name: migration.name })),
  );
});

test("should keep the write floor and skip the backup when only an additive migration is pending", () => {
  openFixture(baselineRelease).close();
  const db = openFixture(additiveRelease);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: 2, writeFloor: 0 });
  assert.deepEqual(backups(), []);
});

test("should back up the database before a destructive migration when one is pending", () => {
  seedThroughAdditiveRelease();
  openFixture(evolution).close();
  const [backup] = backups();
  assert.match(backup ?? "", /^open-workd\.db\.2-3\.\d{8}T\d{9}Z\.bak$/);
  const restored = new DatabaseSync(join(home, "backups", backup!));
  const legacy = restored.prepare("SELECT legacy FROM parent WHERE id = 1").get() as { legacy: string };
  restored.close();
  assert.equal(legacy.legacy, "old");
});

test("should create the backup file 0600 inside a 0700 directory when backing up", () => {
  seedThroughAdditiveRelease();
  openFixture(evolution).close();
  assert.equal(statSync(join(home, "backups")).mode & 0o777, 0o700);
  assert.equal(statSync(join(home, "backups", backups()[0]!)).mode & 0o777, 0o600);
});

test("should raise the write floor to the destructive version when it is applied", () => {
  seedThroughAdditiveRelease();
  const db = openFixture(evolution);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: 3, writeFloor: 3 });
});

test("should keep rows and drop the column when the destructive migration rebuilds the table", () => {
  seedThroughAdditiveRelease();
  const db = openFixture(evolution);
  const parents = db.prepare("SELECT * FROM parent ORDER BY id").all();
  const children = db.prepare("SELECT id, parent_id FROM child ORDER BY id").all();
  db.close();
  assert.deepEqual(parents.map((row) => ({ ...row })), [
    { id: 1, name: "p1", nickname: "n1" },
    { id: 2, name: "p2", nickname: "n2" },
  ]);
  assert.deepEqual(children.map((row) => ({ ...row })), [
    { id: 10, parent_id: 1 },
    { id: 11, parent_id: 2 },
  ]);
});

test("should restore foreign keys when migrations finish", () => {
  seedThroughAdditiveRelease();
  const db = openFixture(evolution);
  const fk = db.prepare("PRAGMA foreign_keys").get() as { foreign_keys: number };
  db.close();
  assert.equal(fk.foreign_keys, 1);
});

test("should roll back and keep the version when a destructive migration fails midway", () => {
  openFixture(baselineRelease).close();
  const seeded = openFixture(additiveRelease);
  // Not backfilled: the NOT NULL rebuild must fail on this row.
  seeded.exec("INSERT INTO parent(id, name, legacy) VALUES (1, 'p1', 'old')");
  seeded.close();
  assert.throws(() => openFixture(evolution), /migration 3 \(20261209175731_drop_legacy\) failed/);
  const db = new DatabaseSync(dbPath);
  const legacy = db.prepare("SELECT legacy FROM parent WHERE id = 1").get() as { legacy: string };
  const state = readSchemaState(db);
  db.close();
  assert.equal(legacy.legacy, "old");
  assert.deepEqual(state, { version: 2, writeFloor: 0 });
});

test("should reject a migration and name the table when it leaves a foreign key violation", () => {
  seedThroughAdditiveRelease();
  const db = new DatabaseSync(dbPath);
  const orphaning = inlineMigration(3, "orphan", ["DELETE FROM parent WHERE id = 1"], { destructive: true, writeFloor: 3 });
  assert.throws(
    () => applyMigrations(db, [orphaning]),
    (error: Error) => error.cause instanceof Error && /foreign key violation in child/.test(error.cause.message),
  );
  const kept = db.prepare("SELECT COUNT(*) AS n FROM parent").get() as { n: number };
  db.close();
  assert.equal(kept.n, 2);
});

test("should open a newer database when the program version is at or above its write floor", () => {
  seedThroughAdditiveRelease();
  // Additive-only newer DB (version 2, floor 0) opened by the baseline-only program (version 1).
  const db = openFixture(baselineRelease);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: 2, writeFloor: 0 });
});

test("should refuse to open with version context when the program is below the write floor", () => {
  seedThroughAdditiveRelease();
  openFixture(evolution).close();
  assert.throws(
    () => openFixture(additiveRelease),
    (error: unknown) =>
      error instanceof SchemaTooNewError &&
      error.message === "节点库结构版本 3 的写入下限为 3,当前程序只支持到 2,请升级 open-workd 或恢复迁移前备份",
  );
});

test("should only check compatibility when opened without migrating", () => {
  openFixture(baselineRelease).close();
  assert.throws(() => openFixture(additiveRelease, false), /结构版本 1 低于程序结构版本 2/);
  const db = new DatabaseSync(dbPath);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: 1, writeFloor: 0 });
});

test("should open an up to date database when opened without migrating", () => {
  openFixture(additiveRelease).close();
  const db = openFixture(additiveRelease, false);
  const state = readSchemaState(db);
  db.close();
  assert.deepEqual(state, { version: 2, writeFloor: 0 });
});

test("should refuse a too new database when opened without migrating", () => {
  seedThroughAdditiveRelease();
  openFixture(evolution).close();
  assert.throws(() => openFixture(additiveRelease, false), SchemaTooNewError);
});

test("should apply a version exactly once when another connection migrates between read and apply", () => {
  const first = new DatabaseSync(dbPath);
  const second = new DatabaseSync(dbPath);
  const migration = inlineMigration(1, "race", ["CREATE TABLE race(x INTEGER)"]);
  // Second connection migrates while the first is between iterating and applying the version.
  function* racing(): Generator<Migration> {
    applyMigrations(second, [migration]);
    yield migration;
  }
  applyMigrations(first, racing());
  const state = readSchemaState(first);
  first.close();
  second.close();
  assert.deepEqual(state, { version: 1, writeFloor: 0 });
});

test("should keep only the newest three backups when backing up repeatedly", () => {
  const db = openDatabase(dbPath);
  backupDatabase(db, dbPath, 1, 2);
  const [oldest] = backups();
  for (let round = 0; round < BACKUPS_KEPT; round++) backupDatabase(db, dbPath, 1, 2);
  db.close();
  const kept = backups();
  assert.equal(kept.length, BACKUPS_KEPT);
  assert.equal(kept.includes(oldest!), false);
});

test("should leave no partial file and keep every good backup when a backup fails", () => {
  const db = openDatabase(dbPath);
  for (let round = 0; round < BACKUPS_KEPT; round++) backupDatabase(db, dbPath, 1, 2);
  const before = backups();
  db.exec("BEGIN"); // VACUUM cannot run inside a transaction: a deterministic mid-backup failure
  assert.throws(() => backupDatabase(db, dbPath, 1, 2), /backup .* failed/);
  db.exec("ROLLBACK");
  db.close();
  assert.deepEqual(backups(), before);
});

test("should refuse with the delete and re-enroll hint when the database has the legacy schema_migrations layout", () => {
  createLegacyDatabase();
  assert.throws(
    () => openDatabase(dbPath),
    (error: unknown) =>
      error instanceof LegacyDatabaseError &&
      error.message === `检测到旧开发版节点库(schema_migrations),该格式未发布不做迁移;请删除 ${dbPath} 后重新执行 open-workd enroll`,
  );
});

test("should leave every table untouched when refusing a legacy database", () => {
  createLegacyDatabase();
  const snapshot = (): string[] => {
    const db = new DatabaseSync(dbPath);
    const names = tableNames(db).sort();
    db.close();
    return names;
  };
  const before = snapshot();
  assert.throws(() => openDatabase(dbPath), LegacyDatabaseError);
  assert.deepEqual(snapshot(), before);
});
