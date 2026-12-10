import { execFile } from "node:child_process";
import { access, constants, statfs } from "node:fs/promises";
import { arch, platform, totalmem, userInfo } from "node:os";

export const EXEC_TIMEOUT_MS = 5_000;
// Exit code used when the process could not be started or was killed (no real exit code exists).
export const EXEC_FAILED_CODE = -1;
const MAX_OUTPUT_BYTES = 1024 * 1024;

export interface ExecResult {
  code: number;
  stdout: string;
  stderr: string;
}

export interface Probe {
  exec(cmd: string, args: string[], options: { timeoutMs: number }): Promise<ExecResult>;
  platform(): string;
  arch(): string;
  nodeVersion(): string;
  totalMem(): number;
  freeBytes(path: string): Promise<number>;
  /** True when the path exists and is readable and writable by the current user. */
  access(path: string): Promise<boolean>;
  username(): string;
  now(): number;
  /** Why the native node-pty module cannot be loaded, or undefined when it loads (terminals need it). */
  ptyLoadError(): Promise<string | undefined>;
}

export function createSystemProbe(): Probe {
  return {
    exec: (cmd, args, { timeoutMs }) =>
      new Promise((resolve) => {
        execFile(cmd, args, { timeout: timeoutMs, maxBuffer: MAX_OUTPUT_BYTES }, (error, stdout, stderr) => {
          if (!error) {
            resolve({ code: 0, stdout, stderr });
            return;
          }
          // A spawn failure or timeout carries a string/undefined code; keep the reason in stderr for the check detail.
          const code = typeof error.code === "number" ? error.code : EXEC_FAILED_CODE;
          resolve({ code, stdout, stderr: stderr || error.message });
        });
      }),
    platform: () => platform(),
    arch: () => arch(),
    nodeVersion: () => process.versions.node,
    totalMem: () => totalmem(),
    freeBytes: async (path) => {
      const stats = await statfs(path);
      return stats.bavail * stats.bsize;
    },
    access: async (path) => {
      try {
        await access(path, constants.R_OK | constants.W_OK);
        return true;
      } catch {
        // Missing or unreadable both mean "not usable as a work dir"; the check reports it as a failed item.
        return false;
      }
    },
    username: () => process.env.USER || userInfo().username,
    now: () => Date.now(),
    ptyLoadError: async () => {
      try {
        // Same lazy import pty-manager uses: a missing prebuild/glibc mismatch only breaks terminals, never startup.
        await import("node-pty");
        return undefined;
      } catch (error) {
        return error instanceof Error ? error.message : String(error);
      }
    },
  };
}
