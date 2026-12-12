import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { AssessmentSchema } from "@ogw/open-workd-protocol";
import { createSystemProbe } from "../doctor/probe.ts";
import { runDoctor } from "../doctor/run.ts";
import { writeApproveMcpConfig } from "../approval-bridge/config.ts";
import { loadIdentity } from "../identity/keys.ts";
import { ensureLayout, resolveHome } from "../paths.ts";
import { KV_CLAUDE_DETECTED, launchCommand } from "../exec/claude-install.ts";
import { ExecHost } from "../exec/host.ts";
import { StreamLog } from "../streams/stream-log.ts";
import { TunnelProxy } from "../tunnel/proxy.ts";
import { clearTunnelPort, writeTunnelPort } from "../tunnel/state.ts";
import { openDatabase } from "../store/db.ts";
import { latestAssessment, setKv } from "../store/repos.ts";
import { readConfig } from "./node-config.ts";
import { ControlLink, EXIT_FAILURE, type ControlLinkTiming } from "./control-link.ts";

export const EXIT_USAGE = 1;
export const RUN_USAGE = "usage: open-workd run\n";

export interface RunDeps {
  env?: NodeJS.ProcessEnv;
  timing?: Partial<ControlLinkTiming>;
  log?: (message: string) => void;
  /** Receives a stop function so the caller (CLI signal handlers / tests) can request graceful exit. */
  onReady?: (stop: () => void) => void;
}

function readVersion(): string {
  const manifest = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as { version: string };
  return manifest.version;
}

export async function runRunCommand(args: string[], deps: RunDeps = {}): Promise<number> {
  const log = deps.log ?? ((message: string) => void process.stderr.write(`${new Date().toISOString()} ${message}\n`));
  try {
    parseArgs({ args, options: {}, strict: true });
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n${RUN_USAGE}`);
    return EXIT_USAGE;
  }
  const layout = resolveHome(deps.env ?? process.env);
  ensureLayout(layout);
  const db = openDatabase(layout.dbFile);
  const streams = new StreamLog(db, layout.streamsDir);
  const exec = new ExecHost({
    layout, streams, log,
    // 探测到的 CC 位置记进节点库:平台只需要知道它在哪,不谋求它装在哪
    recordClaude: (detection) => {
      try {
        setKv(db, KV_CLAUDE_DETECTED, JSON.stringify(detection));
      } catch (error) {
        log(`claude detection not recorded: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
  });
  // 启动即探一次并落库(没装也记下来);失败不影响主流程
  void exec.claude.inspect().catch(() => {});
  let tunnelStop: (() => Promise<void>) | undefined;
  try {
    const identity = loadIdentity(layout, db);
    if (!identity) {
      log("not enrolled; run `open-workd enroll` first");
      return EXIT_FAILURE;
    }
    // Appends are only safe after recovery; do it before the link can serve stream.resume.
    streams.recover();
    const tunnel = new TunnelProxy({ log });
    const tunnelPort = await tunnel.start(readConfig(layout).tunnel_port ?? 0);
    writeTunnelPort(layout, tunnelPort);
    writeApproveMcpConfig(layout);
    tunnelStop = async () => {
      clearTunnelPort(layout);
      await tunnel.stop();
    };
    const probe = createSystemProbe();
    const link = new ControlLink({
      identity,
      layout,
      db,
      streams,
      assess: () => runDoctor({
        probe,
        workDir: readConfig(layout).work_dir ?? process.cwd(),
        server: identity.serverUrl,
        claudeCommand: launchCommand(readConfig(layout), layout),
      }),
      latestAssessment: () => {
        const stored = latestAssessment(db);
        const parsed = stored && AssessmentSchema.safeParse({ verdict: stored.verdict, checked_at: stored.checkedAt, items: stored.items });
        return parsed?.success ? parsed.data : undefined;
      },
      openWorkdVersion: readVersion(),
      tunnel,
      exec,
      timing: deps.timing,
      log,
    });
    deps.onReady?.(() => link.stop());
    return await link.run();
  } finally {
    // Before streams.close(): exits of terminated sessions still write to the stream log.
    await exec.shutdown();
    await tunnelStop?.();
    // Close flushes pending stream writes before the DB goes away.
    streams.close();
    db.close();
  }
}
