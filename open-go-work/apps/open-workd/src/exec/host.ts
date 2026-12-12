import type { ZodType } from "zod";
import {
  FsListParamsSchema,
  FsMkdirParamsSchema,
  FsReadParamsSchema,
  FsRemoveParamsSchema,
  FsRenameParamsSchema,
  FsStatParamsSchema,
  FsWriteParamsSchema,
  ClaudeInspectParamsSchema,
  ClaudeUpgradeParamsSchema,
  GitRunParamsSchema,
  PtyCloseParamsSchema,
  PtyInputParamsSchema,
  PtyOpenParamsSchema,
  PtyResizeParamsSchema,
  SessionCloseStdinParamsSchema,
  SessionInputParamsSchema,
  SessionSignalParamsSchema,
  SessionStartParamsSchema,
  TranscriptListParamsSchema,
  TranscriptReadParamsSchema,
  TranscriptTruncateParamsSchema,
} from "@ogw/open-workd-protocol";
import { effectiveWorkDirs, readConfig } from "../link/node-config.ts";
import { parseParams } from "../link/rpc-error.ts";
import type { NodeLayout } from "../paths.ts";
import type { StreamLog } from "../streams/stream-log.ts";
import { ClaudeInstaller, type ClaudeDetection } from "./claude-install.ts";
import { FsOps } from "./fs-ops.ts";
import { GitRunner } from "./git-run.ts";
import { PathGuard } from "./path-guard.ts";
import { PtyManager } from "./pty-manager.ts";
import { SessionManager } from "./session-manager.ts";
import type { ExecSink } from "./sink.ts";
import { TranscriptOps } from "./transcript-ops.ts";

export interface ExecHostOptions {
  layout: NodeLayout;
  streams: StreamLog;
  ptyIdleTimeoutMs?: number;
  /** Claude Code 探测结果有变化时回调(装配层写进节点库)。 */
  recordClaude?: (detection: ClaudeDetection) => void;
  log?: (message: string) => void;
  /** Claude Code config dir holding `projects/` transcripts; defaults to CLAUDE_CONFIG_DIR or ~/.claude. */
  claudeConfigDir?: () => string;
}

type RequestHandler = (params: unknown) => unknown;
type NotificationHandler = (params: unknown) => void;

function typed<T>(method: string, schema: ZodType<T>, run: (params: T) => unknown): RequestHandler {
  return (params) => run(parseParams(schema, method, params));
}

function typedNotification<T>(method: string, schema: ZodType<T>, run: (params: T) => void): NotificationHandler {
  return (params) => run(parseParams(schema, method, params));
}

/** Everything the node does on the control plane's behalf besides governance: sessions, fs, terminals, git. */
export class ExecHost {
  readonly sessions: SessionManager;
  readonly ptys: PtyManager;
  readonly claude: ClaudeInstaller;
  private sink: ExecSink | undefined;
  private readonly requests: Map<string, RequestHandler>;
  private readonly notifications: Map<string, NotificationHandler>;

  constructor(options: ExecHostOptions) {
    // Re-read on every check so gov.configure takes effect without a restart.
    const guard = new PathGuard(() => effectiveWorkDirs(readConfig(options.layout)));
    const sink = () => this.sink;
    this.sessions = new SessionManager({ layout: options.layout, streams: options.streams, guard, sink, log: options.log });
    this.ptys = new PtyManager({ guard, sink, idleTimeoutMs: options.ptyIdleTimeoutMs, log: options.log });
    this.claude = new ClaudeInstaller({
      layout: options.layout,
      config: () => readConfig(options.layout),
      record: options.recordClaude,
      log: options.log,
    });
    const fs = new FsOps(guard);
    const transcripts = new TranscriptOps(guard, options.claudeConfigDir);
    const git = new GitRunner(guard);
    this.requests = new Map<string, RequestHandler>([
      ["session.start", typed("session.start", SessionStartParamsSchema, (p) => this.sessions.start(p))],
      ["session.signal", typed("session.signal", SessionSignalParamsSchema, (p) => this.sessions.signal(p))],
      ["fs.list", typed("fs.list", FsListParamsSchema, (p) => fs.list(p))],
      ["fs.stat", typed("fs.stat", FsStatParamsSchema, (p) => fs.stat(p))],
      ["fs.read", typed("fs.read", FsReadParamsSchema, (p) => fs.read(p))],
      ["fs.write", typed("fs.write", FsWriteParamsSchema, (p) => fs.write(p))],
      ["fs.mkdir", typed("fs.mkdir", FsMkdirParamsSchema, (p) => fs.mkdir(p))],
      ["fs.remove", typed("fs.remove", FsRemoveParamsSchema, (p) => fs.remove(p))],
      ["fs.rename", typed("fs.rename", FsRenameParamsSchema, (p) => fs.rename(p))],
      ["transcript.list", typed("transcript.list", TranscriptListParamsSchema, (p) => transcripts.list(p))],
      ["transcript.read", typed("transcript.read", TranscriptReadParamsSchema, (p) => transcripts.read(p))],
      ["transcript.truncate", typed("transcript.truncate", TranscriptTruncateParamsSchema, (p) => transcripts.truncate(p))],
      ["pty.open", typed("pty.open", PtyOpenParamsSchema, (p) => this.ptys.openPty(p))],
      ["pty.close", typed("pty.close", PtyCloseParamsSchema, (p) => this.ptys.close(p))],
      ["git.run", typed("git.run", GitRunParamsSchema, (p) => git.run(p))],
      ["claude.inspect", typed("claude.inspect", ClaudeInspectParamsSchema, () => this.claude.inspect())],
      ["claude.upgrade", typed("claude.upgrade", ClaudeUpgradeParamsSchema, () => this.claude.upgrade())],
    ]);
    this.notifications = new Map<string, NotificationHandler>([
      ["session.input", typedNotification("session.input", SessionInputParamsSchema, (p) => this.sessions.input(p))],
      ["session.close_stdin", typedNotification("session.close_stdin", SessionCloseStdinParamsSchema, (p) => this.sessions.closeStdin(p))],
      ["pty.input", typedNotification("pty.input", PtyInputParamsSchema, (p) => this.ptys.input(p))],
      ["pty.resize", typedNotification("pty.resize", PtyResizeParamsSchema, (p) => this.ptys.resize(p))],
    ]);
  }

  handles(method: string): boolean {
    return this.requests.has(method);
  }

  handlesNotification(method: string): boolean {
    return this.notifications.has(method);
  }

  async request(method: string, params: unknown): Promise<unknown> {
    const handler = this.requests.get(method);
    if (!handler) throw new Error(`exec host has no handler for ${method}`);
    return handler(params);
  }

  /** Malformed notifications are dropped by the caller's logging; they have no reply channel for an error. */
  notify(method: string, params: unknown): void {
    this.notifications.get(method)?.(params);
  }

  activeChannels(): number {
    return this.sessions.activeCount() + this.ptys.openCount();
  }

  attach(sink: ExecSink): void {
    this.sink = sink;
    this.sessions.flushPendingExits();
  }

  /** Link lost: sessions keep running (their output is logged), terminals have no reader and are closed. */
  detach(): void {
    this.sink = undefined;
    this.ptys.closeAll();
  }

  async shutdown(): Promise<void> {
    this.sink = undefined;
    this.ptys.closeAll();
    await this.sessions.shutdown();
  }
}
