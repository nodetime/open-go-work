import { spawn, type ChildProcess } from "node:child_process";
import { statSync } from "node:fs";
import { createInterface } from "node:readline";
import type { z } from "zod";
import {
  ERROR_CODES,
  type SessionCloseStdinParamsSchema,
  type SessionInputParamsSchema,
  type SessionSignalParamsSchema,
  type SessionStartParamsSchema,
} from "@ogw/open-workd-protocol";
import { DEFAULT_MAX_CONCURRENCY, effectiveWorkDirs, readConfig, type NodeConfig } from "../link/node-config.ts";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../link/rpc-error.ts";
import type { NodeLayout } from "../paths.ts";
import type { StreamLog } from "../streams/stream-log.ts";
import { buildLaunchSpec } from "./launch.ts";
import type { PathGuard } from "./path-guard.ts";
import type { SinkProvider } from "./sink.ts";

type StartParams = z.infer<typeof SessionStartParamsSchema>;
type InputParams = z.infer<typeof SessionInputParamsSchema>;
type SignalParams = z.infer<typeof SessionSignalParamsSchema>;
type CloseStdinParams = z.infer<typeof SessionCloseStdinParamsSchema>;

const STDERR_TAIL_BYTES = 4096;
const STDOUT_KIND = "stdout";
const BACKLOG_POLL_MS = 250;
const SHUTDOWN_GRACE_MS = 3000;

interface SessionExit {
  channel: string;
  code: number | null;
  signal: string | null;
  stderr_tail: string;
}

interface ActiveSession {
  child: ChildProcess;
  done: Promise<void>;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export interface SessionManagerOptions {
  layout: NodeLayout;
  streams: StreamLog;
  guard: PathGuard;
  sink: SinkProvider;
  log?: (message: string) => void;
}

/** Runs one `claude` process per channel and turns its stdout lines into durable, replayable session.output. */
export class SessionManager {
  private readonly options: SessionManagerOptions;
  private readonly active = new Map<string, ActiveSession>();
  // Channels between the checks in start() and the child's "spawn" event; closes the check-then-act window.
  private readonly starting = new Set<string>();
  // Exits that happened while no link was attached; delivered on the next attach so the control plane never waits forever.
  private readonly pendingExits: SessionExit[] = [];

  constructor(options: SessionManagerOptions) {
    this.options = options;
  }

  inventory(): { running: string[]; pending_exit: string[] } {
    return { running: [...this.active.keys()], pending_exit: this.pendingExits.map((exit) => exit.channel) };
  }

  activeCount(): number {
    return this.active.size;
  }

  async start(params: StartParams): Promise<{ pid: number }> {
    const { layout, guard } = this.options;
    if (this.active.has(params.channel) || this.starting.has(params.channel)) {
      throw new RpcError(ERROR_CODES.concurrencyFull, `channel already has a live process: ${params.channel}`);
    }
    const config = readConfig(layout);
    if (this.active.size + this.starting.size >= (config.max_concurrency ?? DEFAULT_MAX_CONCURRENCY)) {
      throw new RpcError(ERROR_CODES.concurrencyFull, "node is at max_concurrency");
    }
    if (effectiveWorkDirs(config).length === 0) throw new RpcError(ERROR_CODES.pathOutOfBounds, "node has no work_dirs configured");
    const cwd = guard.resolveInside(params.cwd);
    if (!statSync(cwd, { throwIfNoEntry: false })?.isDirectory()) {
      throw new RpcError(JSONRPC_INVALID_PARAMS, `cwd is not a directory: ${params.cwd}`);
    }
    this.starting.add(params.channel);
    try {
      return await this.launch(params, config, cwd);
    } finally {
      this.starting.delete(params.channel);
    }
  }

  private async launch(params: StartParams, config: NodeConfig, cwd: string): Promise<{ pid: number }> {
    const { layout } = this.options;
    const spec = buildLaunchSpec({
      layout,
      config,
      cwd,
      claudeArgs: params.claude_args,
      env: params.env,
      modelSource: params.model_source,
      resumeSessionId: params.resume_session_id,
    });
    // Own process group: SIGTERM/SIGKILL must reach CC's tool subprocesses too, or they outlive the session.
    const child = spawn(spec.command, spec.args, {
      cwd,
      env: spec.env,
      stdio: ["pipe", "pipe", "pipe"],
      detached: process.platform !== "win32",
    });
    await new Promise<void>((resolve, reject) => {
      child.once("spawn", () => resolve());
      child.once("error", (error) => {
        reject(new RpcError(ERROR_CODES.harnessUnavailable, `cannot start ${spec.command}: ${error.message}`));
      });
    });
    const pid = child.pid as number;
    this.active.set(params.channel, { child, done: this.supervise(params.channel, child) });
    return { pid };
  }

  input(params: InputParams): void {
    const session = this.active.get(params.channel);
    if (!session?.child.stdin?.writable) {
      this.options.log?.(`session.input for ${params.channel} dropped: no writable stdin`);
      return;
    }
    session.child.stdin.write(params.data);
  }

  closeStdin(params: CloseStdinParams): void {
    this.active.get(params.channel)?.child.stdin?.end();
  }

  signal(params: SignalParams): { ok: true } {
    const session = this.active.get(params.channel);
    if (!session) throw new RpcError(ERROR_CODES.channelNotFound, `no live process on channel: ${params.channel}`);
    this.kill(session.child, params.signal);
    return { ok: true };
  }

  /** Delivers exits that were queued while the link was down; called by the host on attach. */
  flushPendingExits(): void {
    for (const exit of this.pendingExits.splice(0)) this.deliverExit(exit);
  }

  /** Daemon shutdown: ask politely, then force, so no CC process is orphaned. */
  async shutdown(): Promise<void> {
    const sessions = [...this.active.values()];
    for (const session of sessions) this.kill(session.child, "SIGTERM");
    const timer = setTimeout(() => {
      for (const session of sessions) this.kill(session.child, "SIGKILL");
    }, SHUTDOWN_GRACE_MS);
    try {
      await Promise.all(sessions.map((session) => session.done));
    } finally {
      clearTimeout(timer);
    }
  }

  private kill(child: ChildProcess, signal: NodeJS.Signals): void {
    try {
      if (process.platform !== "win32" && child.pid !== undefined) process.kill(-child.pid, signal);
      else child.kill(signal);
    } catch (error) {
      // ESRCH: the group is already gone, which is the outcome the caller wanted.
      if ((error as NodeJS.ErrnoException).code !== "ESRCH") this.options.log?.(`kill ${signal} failed: ${errorMessage(error)}`);
    }
  }

  private async supervise(channel: string, child: ChildProcess): Promise<void> {
    const { streams, sink, log } = this.options;
    let stderrTail = Buffer.alloc(0);
    child.stderr?.on("data", (chunk: Buffer) => {
      stderrTail = Buffer.concat([stderrTail, chunk]).subarray(-STDERR_TAIL_BYTES);
    });
    child.stdin?.on("error", (error) => log?.(`stdin of ${channel}: ${errorMessage(error)}`));

    const exited = new Promise<{ code: number | null; signal: string | null }>((resolve) => {
      child.once("close", (code, signal) => resolve({ code, signal }));
    });
    const lines = createInterface({ input: child.stdout as NodeJS.ReadableStream, crlfDelay: Infinity });
    try {
      for await (const line of lines) {
        // Durable first: the log is the source of truth, the live frame is only a best-effort copy of it.
        const { seq, ts } = streams.append(channel, line, STDOUT_KIND);
        await sink()?.notify("session.output", { channel, seq, ts, data: line }).catch((error: unknown) => log?.(`session.output for ${channel} not delivered: ${errorMessage(error)}`));
        // Backlog over the limit means the control plane is not acking; stop reading so the pipe applies backpressure.
        while (streams.overBacklog(channel) && child.exitCode === null) {
          await new Promise((resolve) => setTimeout(resolve, BACKLOG_POLL_MS));
        }
      }
    } catch (error) {
      // Cannot persist output (disk full, index error): continuing would silently lose data, so end the session.
      log?.(`session ${channel} output handling failed, terminating: ${errorMessage(error)}`);
      this.kill(child, "SIGKILL");
    }
    const { code, signal } = await exited;
    this.active.delete(channel);
    // A process that printed nothing never created the channel; there is nothing to end.
    if (streams.channels().includes(channel)) streams.end(channel);
    const exit: SessionExit = { channel, code, signal, stderr_tail: stderrTail.toString("utf8") };
    if (sink()) this.deliverExit(exit);
    else this.pendingExits.push(exit);
  }

  private deliverExit(exit: SessionExit): void {
    const sink = this.options.sink();
    if (!sink) {
      this.pendingExits.push(exit);
      return;
    }
    sink.notify("session.exit", exit).catch((error: unknown) => {
      // The link dropped between check and send: keep it for the next attach.
      this.options.log?.(`session.exit for ${exit.channel} not delivered: ${errorMessage(error)}`);
      this.pendingExits.push(exit);
    });
  }
}
