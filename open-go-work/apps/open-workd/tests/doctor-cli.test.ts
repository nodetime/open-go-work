import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { AssessmentSchema } from "@ogw/open-workd-protocol";
import { runDoctorCommand } from "../src/doctor/command.ts";
import { openDatabase } from "../src/store/db.ts";
import { latestAssessment } from "../src/store/repos.ts";
import { fakeProbe } from "./doctor-fakes.ts";

interface Run {
  code: number;
  out: string;
  home: string;
}

async function run(args: string[], probeOptions = {}): Promise<Run> {
  const home = mkdtempSync(join(tmpdir(), "open-workd-doctor-"));
  let out = "";
  const code = await runDoctorCommand(args, {
    probe: fakeProbe(probeOptions),
    env: { OPEN_WORKD_HOME: home },
    write: (text) => {
      out += text;
    },
  });
  return { code, out, home };
}

test("should print Assessment JSON and exit 0 when --json and ready", async () => {
  const { code, out, home } = await run(["--json"]);
  try {
    assert.equal(code, 0);
    assert.equal(AssessmentSchema.safeParse(JSON.parse(out)).success, true);
    assert.equal(JSON.parse(out).verdict, "ready");
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("should exit 2 when blocked", async () => {
  const { code, home } = await run(["--json"], { nodeVersion: "23.0.0" });
  rmSync(home, { recursive: true, force: true });
  assert.equal(code, 2);
});

test("should exit 0 when conditional", async () => {
  const { code, out, home } = await run(["--json"], { totalMem: 1024 ** 3 });
  rmSync(home, { recursive: true, force: true });
  assert.equal(code, 0);
  assert.equal(JSON.parse(out).verdict, "conditional");
});

test("should print PASS FAIL and WARN markers when text mode", async () => {
  const { out, home } = await run([], { nodeVersion: "23.0.0", totalMem: 1024 ** 3 });
  rmSync(home, { recursive: true, force: true });
  assert.match(out, /\[PASS\] os/);
  assert.match(out, /\[FAIL\] node/);
  assert.match(out, /\[WARN\] memory/);
  assert.match(out, /blocked/);
});

test("should persist the result in the assessment table", async () => {
  const { home } = await run(["--json"]);
  const db = openDatabase(join(home, "open-workd.db"));
  try {
    assert.equal(latestAssessment(db)?.verdict, "ready");
  } finally {
    db.close();
    rmSync(home, { recursive: true, force: true });
  }
});

test("should exit 1 when an unknown option is given", async () => {
  const { code, home } = await run(["--bogus"]);
  rmSync(home, { recursive: true, force: true });
  assert.equal(code, 1);
});

test("should still print output and return verdict exit code when persistence fails", async () => {
  const blocker = mkdtempSync(join(tmpdir(), "open-workd-doctor-"));
  const homeAsFile = join(blocker, "file");
  writeFileSync(homeAsFile, "x");
  let out = "";
  const code = await runDoctorCommand(["--json"], {
    probe: fakeProbe({ nodeVersion: "23.0.0" }),
    env: { OPEN_WORKD_HOME: homeAsFile },
    write: (text) => {
      out += text;
    },
  });
  rmSync(blocker, { recursive: true, force: true });
  assert.equal(JSON.parse(out).verdict, "blocked");
  assert.equal(code, 2);
});
