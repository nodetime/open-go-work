import { DOCTOR_FAKE, type Assessment } from "@ogw/open-workd-protocol";

/**
 * TEST-ONLY switch. Never set in production: the control plane refuses any enroll/hello that carries
 * the markers below unless its own OGW_OPEN_WORKD_ALLOW_DOCTOR_FAKE is on. It exists so the end-to-end test
 * can run on CI machines without Docker, where the real doctor is blocked.
 */
export const DOCTOR_FAKE_ENV = "OPEN_WORKD_DOCTOR_FAKE";
const DOCTOR_FAKE_VALUE = "ready";
/** hello capability the control plane keys on (single source: protocol DOCTOR_FAKE). */
export const DOCTOR_FAKE_CAPABILITY = DOCTOR_FAKE.capability;
/** Assessment item id: EnrollRequest has no capabilities field, so the enroll marker rides on the items. */
export const DOCTOR_FAKE_ITEM_ID = DOCTOR_FAKE.itemId;

export function doctorFakeActive(env: NodeJS.ProcessEnv = process.env): boolean {
  return env[DOCTOR_FAKE_ENV] === DOCTOR_FAKE_VALUE;
}

export function nodeCapabilities(env: NodeJS.ProcessEnv = process.env): string[] {
  return doctorFakeActive(env) ? [DOCTOR_FAKE_CAPABILITY] : [];
}

/** Synthetic all-pass assessment; only the marker item tells the control plane it is not real. */
export function fakeReadyAssessment(now: number): Assessment {
  return {
    verdict: "ready",
    checked_at: new Date(now).toISOString(),
    items: [{ id: DOCTOR_FAKE_ITEM_ID, level: "soft", ok: true, detail: "test-only fake" }],
  };
}
