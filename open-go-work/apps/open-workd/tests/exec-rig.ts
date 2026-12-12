import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ExecHost } from "../src/exec/host.ts";
import type { ExecSink } from "../src/exec/sink.ts";
import { mergeConfig, type NodeConfig } from "../src/link/node-config.ts";
import { ensureLayout, resolveHome, type NodeLayout } from "../src/paths.ts";
import { openDatabase } from "../src/store/db.ts";
import { StreamLog } from "../src/streams/stream-log.ts";

export const FAKE_CLAUDE = new URL("./fixtures/fake-claude.mjs", import.meta.url).pathname;

export interface SinkFrame {
  method: string;
  params: Record<string, unknown>;
}

export interface ExecRig {
  home: string;
  /** Real path of the whitelisted work dir. */
  work: string;
  /** A real directory next to it that is NOT whitelisted. */
  outside: string;
  /** Stand-in for the node user's Claude Code config dir (CLAUDE_CONFIG_DIR / ~/.claude). */
  claude: string;
  layout: NodeLayout;
  streams: StreamLog;
  host: ExecHost;
  frames: SinkFrame[];
  sink: ExecSink;
  attach(): void;
  waitForFrame(predicate: (frame: SinkFrame) => boolean, timeoutMs?: number): Promise<SinkFrame>;
}

export async function withExecRig(body: (rig: ExecRig) => Promise<void>, config: NodeConfig = {}, ptyIdleTimeoutMs?: number): Promise<void> {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "open-workd-exec-")));
  const home = join(root, "home");
  const work = join(root, "work");
  const outside = join(root, "outside");
  const claude = join(root, "claude");
  mkdirSync(work);
  mkdirSync(outside);
  mkdirSync(claude);
  const layout = resolveHome({ OPEN_WORKD_HOME: home });
  ensureLayout(layout);
  mergeConfig(layout, { work_dirs: [work], claude_command: FAKE_CLAUDE, ...config });
  const db = openDatabase(layout.dbFile);
  const streams = new StreamLog(db, layout.streamsDir);
  streams.recover();
  const host = new ExecHost({ layout, streams, ptyIdleTimeoutMs, claudeConfigDir: () => claude });
  const frames: SinkFrame[] = [];
  const waiters: { predicate: (frame: SinkFrame) => boolean; resolve: (frame: SinkFrame) => void }[] = [];
  const sink: ExecSink = {
    notify: async (method, params) => {
      const frame = { method, params: params as Record<string, unknown> };
      frames.push(frame);
      for (const waiter of waiters.filter((entry) => entry.predicate(frame))) waiter.resolve(frame);
    },
  };
  const rig: ExecRig = {
    home,
    work,
    outside,
    claude,
    layout,
    streams,
    host,
    frames,
    sink,
    attach: () => host.attach(sink),
    waitForFrame: (predicate, timeoutMs = 5000) => {
      const existing = frames.find(predicate);
      if (existing) return Promise.resolve(existing);
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("timed out waiting for frame")), timeoutMs);
        waiters.push({
          predicate,
          resolve: (frame) => {
            clearTimeout(timer);
            resolve(frame);
          },
        });
      });
    },
  };
  rig.attach();
  try {
    await body(rig);
  } finally {
    await host.shutdown();
    streams.close();
    db.close();
    rmSync(root, { recursive: true, force: true });
  }
}

export function writeProjectSettings(cwd: string, env: Record<string, unknown>): void {
  mkdirSync(join(cwd, ".claude"), { recursive: true });
  writeFileSync(join(cwd, ".claude", "settings.json"), JSON.stringify({ env }));
}
