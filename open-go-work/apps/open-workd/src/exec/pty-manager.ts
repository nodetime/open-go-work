import { existsSync, statSync } from "node:fs";
import type { IPty } from "node-pty";
import type { z } from "zod";
import {
  ERROR_CODES,
  type PtyCloseParamsSchema,
  type PtyInputParamsSchema,
  type PtyOpenParamsSchema,
  type PtyResizeParamsSchema,
} from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../link/rpc-error.ts";
import type { PathGuard } from "./path-guard.ts";
import type { SinkProvider } from "./sink.ts";

type OpenParams = z.infer<typeof PtyOpenParamsSchema>;
type InputParams = z.infer<typeof PtyInputParamsSchema>;
type ResizeParams = z.infer<typeof PtyResizeParamsSchema>;
type CloseParams = z.infer<typeof PtyCloseParamsSchema>;

// ADR-015: an unattended terminal is closed after 10 minutes without traffic in either direction.
export const PTY_IDLE_TIMEOUT_MS = 10 * 60 * 1000;
export const PTY_MAX_OPEN = 8;
const TERM_NAME = "xterm-256color";
const POSIX_LOGIN_FLAG = "-l";
const POSIX_FALLBACK_SHELL = "/bin/sh";
const WINDOWS_FALLBACK_SHELL = "powershell.exe";
// /bin/sh 在 Debian/Ubuntu 上是 dash:无 readline,TAB 补全/历史编辑全没有,
// 终端体验直坠。守护进程(systemd)环境通常没有 $SHELL,不能只依赖它。
const POSIX_SHELL_CANDIDATES = ["/bin/bash", "/usr/bin/bash"];

/** 终端用哪个 shell:SHELL 环境变量(部署时可显式指定)> bash 探测 > sh 兜底。 */
export function resolvePosixShell(
  env: NodeJS.ProcessEnv = process.env,
  exists: (path: string) => boolean = existsSync,
): string {
  const configured = env.SHELL;
  if (configured && exists(configured)) return configured;
  return POSIX_SHELL_CANDIDATES.find(exists) ?? POSIX_FALLBACK_SHELL;
}
// node-pty reports a killing signal as a number; the wire format has only `code`, so use the shell convention.
const SIGNAL_EXIT_BASE = 128;

export interface PtyManagerOptions {
  guard: PathGuard;
  sink: SinkProvider;
  idleTimeoutMs?: number;
  log?: (message: string) => void;
}

interface OpenPty {
  pty: IPty;
  idle: NodeJS.Timeout | undefined;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** Login shells behind pty.*; output and exit go to the control plane, which owns the browser end. */
export class PtyManager {
  private readonly options: PtyManagerOptions;
  private readonly open = new Map<string, OpenPty>();
  private readonly idleTimeoutMs: number;

  constructor(options: PtyManagerOptions) {
    this.options = options;
    this.idleTimeoutMs = options.idleTimeoutMs ?? PTY_IDLE_TIMEOUT_MS;
  }

  openCount(): number {
    return this.open.size;
  }

  async openPty(params: OpenParams): Promise<{ ok: true }> {
    if (this.open.has(params.pty_id)) throw new RpcError(ERROR_CODES.concurrencyFull, `pty already open: ${params.pty_id}`);
    if (this.open.size >= PTY_MAX_OPEN) throw new RpcError(ERROR_CODES.concurrencyFull, "too many open terminals");
    const cwd = this.options.guard.resolveInside(params.cwd);
    if (!statSync(cwd, { throwIfNoEntry: false })?.isDirectory()) {
      throw new RpcError(JSONRPC_INVALID_PARAMS, `cwd is not a directory: ${params.cwd}`);
    }
    // Loaded on demand: a missing native build must fail pty.open, not take the whole daemon down at startup.
    const nodePty = await import("node-pty");
    const windows = process.platform === "win32";
    const shell = windows
      ? (process.env.ComSpec ?? WINDOWS_FALLBACK_SHELL)
      : resolvePosixShell();
    let pty: IPty;
    try {
      pty = nodePty.spawn(shell, windows ? [] : [POSIX_LOGIN_FLAG], {
        name: TERM_NAME,
        cols: params.cols,
        rows: params.rows,
        cwd,
        env: { ...process.env, TERM: TERM_NAME } as Record<string, string>,
      });
    } catch (error) {
      throw new RpcError(ERROR_CODES.harnessUnavailable, `cannot start shell ${shell}: ${errorMessage(error)}`);
    }
    const entry: OpenPty = { pty, idle: undefined };
    this.open.set(params.pty_id, entry);
    this.touch(params.pty_id, entry);
    pty.onData((data) => {
      this.touch(params.pty_id, entry);
      this.notify("pty.output", { pty_id: params.pty_id, data_base64: Buffer.from(data, "utf8").toString("base64") });
    });
    pty.onExit(({ exitCode, signal }) => {
      clearTimeout(entry.idle);
      if (this.open.get(params.pty_id) === entry) this.open.delete(params.pty_id);
      this.notify("pty.exit", { pty_id: params.pty_id, code: signal ? SIGNAL_EXIT_BASE + signal : exitCode });
    });
    return { ok: true };
  }

  input(params: InputParams): void {
    const entry = this.open.get(params.pty_id);
    if (!entry) return;
    this.touch(params.pty_id, entry);
    entry.pty.write(Buffer.from(params.data_base64, "base64").toString("utf8"));
  }

  resize(params: ResizeParams): void {
    const entry = this.open.get(params.pty_id);
    if (!entry) return;
    try {
      entry.pty.resize(params.cols, params.rows);
    } catch (error) {
      // The shell exited between lookup and resize; its pty.exit is already on the way.
      this.options.log?.(`pty.resize ${params.pty_id} ignored: ${errorMessage(error)}`);
    }
  }

  close(params: CloseParams): { ok: true } {
    const entry = this.open.get(params.pty_id);
    if (!entry) throw new RpcError(ERROR_CODES.channelNotFound, `pty not found: ${params.pty_id}`);
    entry.pty.kill();
    return { ok: true };
  }

  /** Kills every terminal; used when the link drops (nobody can read them) and at shutdown. */
  closeAll(): void {
    for (const entry of this.open.values()) entry.pty.kill();
  }

  private touch(ptyId: string, entry: OpenPty): void {
    clearTimeout(entry.idle);
    entry.idle = setTimeout(() => {
      this.options.log?.(`pty ${ptyId} idle for ${this.idleTimeoutMs}ms; closing`);
      entry.pty.kill();
    }, this.idleTimeoutMs);
    entry.idle.unref();
  }

  private notify(method: string, params: unknown): void {
    this.options.sink()?.notify(method, params).catch((error: unknown) => {
      this.options.log?.(`${method} not delivered: ${errorMessage(error)}`);
    });
  }
}
