import { AssessmentSchema, type Assessment } from "@ogw/workd-protocol";
import { CHECKS, type CheckContext } from "./checks.ts";
import type { Probe } from "./probe.ts";

export interface DoctorOptions {
  probe: Probe;
  workDir: string;
  server?: string;
  fetchImpl?: typeof fetch;
}

export async function runDoctor(options: DoctorOptions): Promise<Assessment> {
  const context: CheckContext = {
    probe: options.probe,
    workDir: options.workDir,
    server: options.server,
    fetchImpl: options.fetchImpl ?? fetch,
  };
  const items = await Promise.all(
    CHECKS.map(async (check) => {
      const outcome = await check.run(context);
      return {
        id: check.id,
        level: check.level,
        ok: outcome.ok,
        detail: outcome.detail,
        ...(outcome.ok || !outcome.fix ? {} : { fix: outcome.fix }),
      };
    }),
  );
  const hardFailed = items.some((item) => item.level === "hard" && !item.ok);
  const softFailed = items.some((item) => item.level === "soft" && !item.ok);
  const verdict = hardFailed ? "blocked" : softFailed ? "conditional" : "ready";
  // Parse (not just type) so a drifting check can never emit something the control plane would reject.
  return AssessmentSchema.parse({ verdict, checked_at: new Date(options.probe.now()).toISOString(), items });
}
