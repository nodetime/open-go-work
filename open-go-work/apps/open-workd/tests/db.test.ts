import assert from "node:assert/strict";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { DatabaseSync } from "node:sqlite";
import { MIGRATIONS, migrate, openDatabase } from "../src/store/db.ts";
import {
  appendAudit,
  getKv,
  getReceipt,
  latestAssessment,
  listUnreportedAudit,
  markAuditReported,
  putReceipt,
  saveAssessment,
  setKv,
} from "../src/store/repos.ts";

let home: string;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "open-workd-test-"));
});
afterEach(() => {
  rmSync(home, { recursive: true, force: true });
});

function open() {
  const layout = resolveHome({ OPEN_WORKD_HOME: join(home, "node") });
  ensureLayout(layout);
  return { layout, db: openDatabase(layout.dbFile) };
}

test("should use OPEN_WORKD_HOME when env override is set", () => {
  assert.equal(resolveHome({ OPEN_WORKD_HOME: "/x/y" }).home, "/x/y");
});

test("should default to ~/.open-workd when env override is absent", () => {
  assert.match(resolveHome({}).home, /\.open-workd$/);
});

test("should create layout directories with mode 0700 when ensureLayout runs", () => {
  const { layout } = open();
  for (const dir of [layout.home, layout.identityDir, layout.streamsDir, layout.runDir, layout.logsDir]) {
    assert.equal(statSync(dir).mode & 0o777, 0o700, dir);
  }
});

test("should create db file with mode 0600 when database opens", () => {
  const { layout, db } = open();
  db.close();
  assert.equal(statSync(layout.dbFile).mode & 0o777, 0o600);
});

test("should enable WAL and foreign keys when database opens", () => {
  const { db } = open();
  const mode = db.prepare("PRAGMA journal_mode").get() as { journal_mode: string };
  const fk = db.prepare("PRAGMA foreign_keys").get() as { foreign_keys: number };
  assert.equal(mode.journal_mode, "wal");
  assert.equal(fk.foreign_keys, 1);
  db.close();
});

test("should apply each migration once when database is opened twice", () => {
  const { layout, db } = open();
  db.close();
  const again = openDatabase(layout.dbFile);
  const rows = again.prepare("SELECT version FROM schema_migrations").all();
  assert.equal(rows.length, MIGRATIONS.length);
  again.close();
});

test("should create all version 1 tables when database opens", () => {
  const { db } = open();
  const names = (db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all() as { name: string }[]).map(
    (row) => row.name,
  );
  for (const table of [
    "kv", "command_receipt", "audit_log", "assessment",
    "stream_index", "stream_cursor", "deployment", "upgrade_history",
  ]) {
    assert.ok(names.includes(table), table);
  }
  db.close();
});

test("should return stored value when kv is set then get", () => {
  const { db } = open();
  assert.equal(getKv(db, "k"), undefined);
  setKv(db, "k", "v1");
  setKv(db, "k", "v2");
  assert.equal(getKv(db, "k"), "v2");
  db.close();
});

test("should keep first result when receipt is put twice with same request id", () => {
  const { db } = open();
  putReceipt(db, { requestId: "r1", method: "m", resultJson: '{"a":1}' });
  putReceipt(db, { requestId: "r1", method: "m", resultJson: '{"a":2}' });
  assert.equal(getReceipt(db, "r1")?.resultJson, '{"a":1}');
  assert.equal(getReceipt(db, "nope"), undefined);
  db.close();
});

test("should list only unreported audit entries when some are marked reported", () => {
  const { db } = open();
  const first = appendAudit(db, "a1", { x: 1 });
  appendAudit(db, "a2", { x: 2 });
  markAuditReported(db, [first]);
  const pending = listUnreportedAudit(db);
  assert.deepEqual(pending.map((entry) => entry.action), ["a2"]);
  assert.deepEqual(pending[0]?.detail, { x: 2 });
  db.close();
});

test("should return newest assessment when several are saved", () => {
  const { db } = open();
  assert.equal(latestAssessment(db), undefined);
  saveAssessment(db, "fail", [{ id: "a" }]);
  saveAssessment(db, "pass", [{ id: "b" }]);
  const latest = latestAssessment(db);
  assert.equal(latest?.verdict, "pass");
  assert.deepEqual(latest?.items, [{ id: "b" }]);
  db.close();
});

test("should apply a version exactly once when another connection migrates between read and apply", () => {
  const path = join(home, "race.db");
  const first = new DatabaseSync(path);
  const second = new DatabaseSync(path);
  const migration = { version: 1, sql: "CREATE TABLE race(x INTEGER)" };
  // Second connection migrates while the first is between iterating and applying the version.
  function* racing() {
    migrate(second, [migration]);
    yield migration;
  }
  migrate(first, racing());
  const rows = first.prepare("SELECT version FROM schema_migrations").all();
  assert.equal(rows.length, 1);
  first.close();
  second.close();
});

test("should include table context when stored JSON is corrupt", () => {
  const { db } = open();
  db.prepare("INSERT INTO audit_log(at, action, detail_json) VALUES ('t','a','{bad')").run();
  assert.throws(() => listUnreportedAudit(db), /audit_log\.detail_json/);
  db.close();
});
