import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { DatabaseSync } from "node:sqlite";
import { afterEach, beforeEach, test } from "node:test";
import { runDoctorCommand } from "../src/doctor/command.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { APP_SCHEMA_VERSION, EXIT_SCHEMA_REFUSED } from "../src/store/migrate.ts";
import { fakeProbe } from "./doctor-fakes.ts";

const CLI = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
const FUTURE_VERSION = 99;

let home: string;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "open-workd-too-new-"));
  const layout = resolveHome({ OPEN_WORKD_HOME: home });
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  // As if a newer open-workd had applied a destructive migration FUTURE_VERSION.
  const pad = db.prepare("INSERT INTO __drizzle_migrations(hash, created_at, name, applied_at) VALUES (?, ?, ?, ?)");
  for (let version = APP_SCHEMA_VERSION + 1; version <= FUTURE_VERSION; version++) pad.run(`h${version}`, version, `future_${version}`, "t");
  db.prepare("INSERT INTO schema_meta(key, value) VALUES ('write_floor', ?)").run(String(FUTURE_VERSION));
  db.close();
});
afterEach(() => {
  rmSync(home, { recursive: true, force: true });
});

for (const command of ["status", "run"]) {
  test(`should exit 6 with the version message when ${command} opens a too new database`, () => {
    const result = spawnSync(process.execPath, [CLI, command], {
      env: { ...process.env, OPEN_WORKD_HOME: home },
      encoding: "utf8",
    });
    assert.equal(result.status, EXIT_SCHEMA_REFUSED, result.stderr);
    assert.match(result.stderr, /节点库结构版本 99 的写入下限为 99/);
  });
}

test("should print the assessment and exit 6 when doctor cannot write a too new database", async () => {
  let out = "";
  const code = await runDoctorCommand(["--json"], {
    probe: fakeProbe(),
    env: { OPEN_WORKD_HOME: home },
    write: (text) => {
      out += text;
    },
  });
  assert.equal(code, EXIT_SCHEMA_REFUSED);
  assert.equal(JSON.parse(out).verdict, "ready");
});

test("should exit 6 with the re-enroll hint when status opens a legacy dev database", () => {
  const legacyHome = mkdtempSync(join(tmpdir(), "open-workd-legacy-"));
  try {
    const legacy = new DatabaseSync(join(legacyHome, "open-workd.db"));
    legacy.exec("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT)");
    legacy.exec("INSERT INTO schema_migrations(version, applied_at) VALUES (1, 't')");
    legacy.close();
    const result = spawnSync(process.execPath, [CLI, "status"], {
      env: { ...process.env, OPEN_WORKD_HOME: legacyHome },
      encoding: "utf8",
    });
    assert.equal(result.status, EXIT_SCHEMA_REFUSED, result.stderr);
    assert.match(result.stderr, /检测到旧开发版节点库/);
  } finally {
    rmSync(legacyHome, { recursive: true, force: true });
  }
});
