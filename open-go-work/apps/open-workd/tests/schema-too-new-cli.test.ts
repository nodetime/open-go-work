import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, test } from "node:test";
import { runDoctorCommand } from "../src/doctor/command.ts";
import { ensureLayout, resolveHome } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { EXIT_SCHEMA_TOO_NEW } from "../src/store/migrate.ts";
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
  db.prepare("UPDATE schema_meta SET value = ? WHERE key IN ('schema_version', 'write_floor')").run(String(FUTURE_VERSION));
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
    assert.equal(result.status, EXIT_SCHEMA_TOO_NEW, result.stderr);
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
  assert.equal(code, EXIT_SCHEMA_TOO_NEW);
  assert.equal(JSON.parse(out).verdict, "ready");
});
