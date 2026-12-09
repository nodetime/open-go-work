import { parseArgs } from "node:util";
import { join, resolve } from "node:path";
import type { Assessment } from "@ogw/workd-protocol";
import { ensureLayout, resolveHome } from "../paths.ts";
import { openDatabase } from "../store/db.ts";
import { saveAssessment } from "../store/repos.ts";
import { createSystemProbe, type Probe } from "./probe.ts";
import { runDoctor } from "./run.ts";

export const EXIT_OK = 0;
export const EXIT_BLOCKED = 2;
export const DOCTOR_USAGE = "usage: open-workd doctor [--server URL] [--work-dir PATH] [--json]\n";

export interface DoctorCommandDeps {
  probe?: Probe;
  env?: NodeJS.ProcessEnv;
  fetchImpl?: typeof fetch;
  write?: (text: string) => void;
}

function renderText(assessment: Assessment): string {
  const lines = assessment.items.map((item) => {
    const marker = item.ok ? "[PASS]" : item.level === "hard" ? "[FAIL]" : "[WARN]";
    const fix = item.ok || !item.fix ? "" : `\n       fix: ${item.fix}`;
    return `${marker} ${item.id}: ${item.detail}${fix}`;
  });
  return `${lines.join("\n")}\n\nverdict: ${assessment.verdict}\n`;
}

export async function runDoctorCommand(args: string[], deps: DoctorCommandDeps = {}): Promise<number> {
  const write = deps.write ?? ((text: string) => void process.stdout.write(text));
  let values: { server?: string; "work-dir"?: string; json?: boolean };
  try {
    ({ values } = parseArgs({
      args,
      options: { server: { type: "string" }, "work-dir": { type: "string" }, json: { type: "boolean" } },
      strict: true,
    }));
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n${DOCTOR_USAGE}`);
    return EXIT_BLOCKED;
  }

  const assessment = await runDoctor({
    probe: deps.probe ?? createSystemProbe(),
    workDir: resolve(values["work-dir"] ?? process.cwd()),
    server: values.server,
    fetchImpl: deps.fetchImpl,
  });

  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(join(layout.home, "workd.db"));
  try {
    saveAssessment(db, assessment.verdict, assessment.items);
  } finally {
    db.close();
  }

  write(values.json ? `${JSON.stringify(assessment, null, 2)}\n` : renderText(assessment));
  return assessment.verdict === "blocked" ? EXIT_BLOCKED : EXIT_OK;
}
