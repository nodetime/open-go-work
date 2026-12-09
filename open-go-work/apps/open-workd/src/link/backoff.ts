import { TIMING } from "@ogw/open-workd-protocol";

const MS_PER_SECOND = 1000;

export interface BackoffOptions {
  baseMs?: number;
  capMs?: number;
  jitterRatio?: number;
  /** Returns [0,1); injectable so tests are deterministic. */
  random?: () => number;
}

/** attempt 0 -> base, doubling up to cap, then 0..jitterRatio extra so a fleet does not reconnect in lockstep. */
export function backoffDelayMs(attempt: number, options: BackoffOptions = {}): number {
  const baseMs = options.baseMs ?? TIMING.reconnectBackoffInitialSeconds * MS_PER_SECOND;
  const capMs = options.capMs ?? TIMING.reconnectBackoffMaxSeconds * MS_PER_SECOND;
  const jitterRatio = options.jitterRatio ?? TIMING.reconnectJitterRatio;
  const random = options.random ?? Math.random;
  const exponential = Math.min(capMs, baseMs * 2 ** Math.min(attempt, 30));
  return Math.round(exponential * (1 + jitterRatio * random()));
}
