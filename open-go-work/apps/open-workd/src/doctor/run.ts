import { AssessmentSchema, type Assessment } from "@ogw/open-workd-protocol";
import { CHECKS, fetchHealth, type CheckContext, type CheckOutcome, type HealthResult } from "./checks.ts";
import { doctorFakeActive, fakeReadyAssessment } from "./fake.ts";
import type { Probe } from "./probe.ts";

export interface DoctorOptions {
  probe: Probe;
  workDir: string;
  server?: string;
  claudeCommand?: string;
  fetchImpl?: typeof fetch;
  env?: NodeJS.ProcessEnv;
}

export async function runDoctor(options: DoctorOptions): Promise<Assessment> {
  // Test-only short circuit (see fake.ts); the real checks are skipped entirely.
  if (doctorFakeActive(options.env)) return fakeReadyAssessment(options.probe.now());
  const fetchImpl = options.fetchImpl ?? fetch;
  let healthRequest: Promise<HealthResult> | undefined;
  const context: CheckContext = {
    probe: options.probe,
    workDir: options.workDir,
    claudeCommand: options.claudeCommand ?? "claude",
    server: options.server,
    health: () => {
      healthRequest ??= fetchHealth(options.server ?? "", fetchImpl);
      return healthRequest;
    },
  };
  const items = await Promise.all(
    CHECKS.map(async (check) => {
      // One throwing check must not discard the whole assessment (the daemon calls this repeatedly).
      let outcome: CheckOutcome;
      try {
        outcome = await check.run(context);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        outcome = { ok: false, detail: `检查执行失败: ${message}` };
      }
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
