import { execFile, spawn } from "node:child_process";
import { closeSync, mkdirSync, openSync, writeFileSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { join } from "node:path";

export type SupervisorKind = "systemd-system" | "systemd-user" | "process";
export type UnitKind = Exclude<SupervisorKind, "process">;

export const SUPERVISOR_FLAG_VALUES = ["auto", "process", "systemd-user", "systemd-system"] as const;

const UNIT_NAME = "open-workd.service";
const EXEC_TIMEOUT_MS = 30_000;
const SYSTEM_UNIT_DIR = "/etc/systemd/system";
const RESTART_DELAY_SECONDS = 5;
const START_LIMIT_INTERVAL_SECONDS = 300;
const START_LIMIT_BURST = 10;
const PERMANENT_EXIT_CODES = "3 4 5 6";
const REBOOT_WARNING = "机器重启后不会自启(没有可用的 systemd 托管)";

export interface ExecOutcome {
  code: number;
  stdout: string;
  stderr: string;
}

export interface SupervisorEnv {
  uid: number;
  username: string;
  exec(cmd: string, args: string[]): Promise<ExecOutcome>;
}

export interface SpawnOptions {
  logFile: string;
  env: NodeJS.ProcessEnv;
}

export interface SupervisorDeps {
  env: SupervisorEnv;
  unitDir(kind: UnitKind): string;
  spawnDetached(command: string, args: string[], options: SpawnOptions): void;
}

export interface ServiceSpec {
  nodeBin: string;
  cliPath: string;
  home: string;
  pathEnv: string;
}

const isRunning = (outcome: ExecOutcome): boolean => /^(running|degraded)$/.test(outcome.stdout.trim());

interface ChoiceRule {
  kind: SupervisorKind;
  applies(env: SupervisorEnv): Promise<boolean>;
}

// Ordered table, first match wins; adding a supervisor (e.g. launchd) is one more row.
const CHOICE_RULES: ChoiceRule[] = [
  {
    kind: "systemd-system",
    applies: async (env) => env.uid === 0 && isRunning(await env.exec("systemctl", ["is-system-running"])),
  },
  {
    kind: "systemd-user",
    applies: async (env) => {
      if (env.uid === 0 || !isRunning(await env.exec("systemctl", ["--user", "is-system-running"]))) return false;
      // Without linger the user manager stops at logout and takes the node with it.
      const linger = await env.exec("loginctl", ["show-user", env.username, "-p", "Linger"]);
      return linger.code === 0 && /Linger=yes/.test(linger.stdout);
    },
  },
];

export async function chooseSupervisor(env: SupervisorEnv): Promise<SupervisorKind> {
  for (const rule of CHOICE_RULES) {
    if (await rule.applies(env)) return rule.kind;
  }
  return "process";
}

// systemd treats % as a specifier and splits ExecStart on whitespace, so both need escaping.
const escapeSystemd = (value: string): string => value.replaceAll("\\", "\\\\").replaceAll('"', '\\"').replaceAll("%", "%%");
const quoteIfNeeded = (value: string): string => (/[\s"\\%]/.test(value) ? `"${escapeSystemd(value)}"` : value);

export function renderUnit(kind: UnitKind, spec: ServiceSpec): string {
  const system = kind === "systemd-system";
  return [
    "[Unit]",
    "Description=open-workd node",
    // 永久性故障(如本机没有身份)不能无限重启:5 分钟内启动超过 10 次就停下,留给人处理
    `StartLimitIntervalSec=${START_LIMIT_INTERVAL_SECONDS}`,
    `StartLimitBurst=${START_LIMIT_BURST}`,
    // The user manager has no network-online.target; naming it there only produces warnings.
    ...(system ? ["After=network-online.target", "Wants=network-online.target"] : []),
    "",
    "[Service]",
    `ExecStart=${quoteIfNeeded(spec.nodeBin)} ${quoteIfNeeded(spec.cliPath)} run`,
    `Environment="PATH=${escapeSystemd(spec.pathEnv)}"`,
    `Environment=${/[\s"\\%]/.test(spec.home) ? `"OPEN_WORKD_HOME=${escapeSystemd(spec.home)}"` : `OPEN_WORKD_HOME=${spec.home}`}`,
    // 只在崩溃时拉起。run 被吊销或收到信号时正常退出(0),不能被 systemd 每 5 秒拉一次;
    // 3 被拒绝、4 被新实例顶替、5 协议不兼容、6 库被拒:都需要人处理,重启没有意义
    "Restart=on-failure",
    `RestartPreventExitStatus=${PERMANENT_EXIT_CODES}`,
    `RestartSec=${RESTART_DELAY_SECONDS}`,
    "",
    "[Install]",
    `WantedBy=${system ? "multi-user.target" : "default.target"}`,
    "",
  ].join("\n");
}

async function runSystemctl(deps: SupervisorDeps, scope: string[], args: string[]): Promise<void> {
  const outcome = await deps.env.exec("systemctl", [...scope, ...args]);
  if (outcome.code !== 0) {
    throw new Error(`systemctl ${[...scope, ...args].join(" ")} failed (exit ${outcome.code}): ${(outcome.stderr || outcome.stdout).trim()}`);
  }
}

export interface InstallSupervisorOptions {
  /** Reinstall: the old process still runs the old identity, and `enable --now` leaves a running service untouched. */
  restart?: boolean;
}

export async function installSupervisor(
  kind: SupervisorKind,
  spec: ServiceSpec,
  deps: SupervisorDeps,
  options: InstallSupervisorOptions = {},
): Promise<{ kind: SupervisorKind; warning?: string }> {
  if (kind === "process") {
    deps.spawnDetached(spec.nodeBin, [spec.cliPath, "run"], {
      logFile: join(spec.home, "logs", "node.log"),
      env: { ...process.env, PATH: spec.pathEnv, OPEN_WORKD_HOME: spec.home },
    });
    return { kind, warning: REBOOT_WARNING };
  }
  const directory = deps.unitDir(kind);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, UNIT_NAME), renderUnit(kind, spec), { mode: 0o644 });
  const scope = kind === "systemd-user" ? ["--user"] : [];
  await runSystemctl(deps, scope, ["daemon-reload"]);
  await runSystemctl(deps, scope, ["enable", "--now", UNIT_NAME]);
  if (options.restart) await runSystemctl(deps, scope, ["restart", UNIT_NAME]);
  return { kind };
}

export function createSystemSupervisorDeps(): SupervisorDeps {
  const uid = process.getuid?.() ?? -1;
  return {
    env: {
      uid,
      username: process.env.USER || userInfo().username,
      exec: (cmd, args) =>
        new Promise((resolve) => {
          // A non-login SSH session often lacks XDG_RUNTIME_DIR, which `systemctl --user` needs to find the bus.
          const env = { ...process.env, XDG_RUNTIME_DIR: process.env.XDG_RUNTIME_DIR ?? `/run/user/${uid}` };
          execFile(cmd, args, { timeout: EXEC_TIMEOUT_MS, env }, (error, stdout, stderr) => {
            const code = error ? (typeof error.code === "number" ? error.code : -1) : 0;
            resolve({ code, stdout, stderr: stderr || (error?.message ?? "") });
          });
        }),
    },
    unitDir: (kind) => (kind === "systemd-system" ? SYSTEM_UNIT_DIR : join(homedir(), ".config", "systemd", "user")),
    spawnDetached: (command, args, options) => {
      mkdirSync(join(options.logFile, ".."), { recursive: true });
      const log = openSync(options.logFile, "a");
      try {
        // Detached + own session: the node must outlive the SSH session that started it.
        spawn(command, args, { detached: true, stdio: ["ignore", log, log], env: options.env }).unref();
      } finally {
        closeSync(log);
      }
    },
  };
}
