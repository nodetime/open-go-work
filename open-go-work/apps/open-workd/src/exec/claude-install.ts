import { spawn } from "node:child_process";
import { accessSync, constants, existsSync, realpathSync, statSync } from "node:fs";
import { delimiter, dirname, join, resolve } from "node:path";
import { DEFAULT_CLAUDE_COMMAND, type NodeConfig } from "../link/node-config.ts";
import type { NodeLayout } from "../paths.ts";

/** Claude Code 的探测、安装与升级,全部在节点上做(2026-12-12)。
 *
 * 原则:纳管不等于接管。平台不谋求 CC 装在平台指定的位置,只需要知道它在哪——
 *   - 节点显式配置了 claude_command:只认它。
 *   - 机器 PATH 上原有的:就用原有的(多份安装时按 PATH 顺序,和机器主人自己的习惯一致)。
 *   - 都没有,且平台此前装过一份(~/.open-workd/claude,不在 PATH 里):用平台那份。
 *   - 彻底没有:按平台的逻辑装一份(平台目录,不碰系统环境,也不改节点配置)。
 * 探测结果记进节点库(KV claude_detected),`open-workd status` 可见。
 * 升级走那份安装原有的路:npm 全局的用同一前缀下的 node/npm 原地升,原生安装器走 claude update;
 * 认不出安装方式就不动——装第二份只会让「升级了 A、启动的是 B」。 */
const PACKAGE = "@anthropic-ai/claude-code";
const MAX_LINES = 200;
const ERROR_TAIL_CHARS = 400;
const VERSION_RE = /(\d+\.\d+\.\d+)/;
const NPM_GLOBAL_RE = /^(.*?)(?:\/lib)?\/node_modules\/@anthropic-ai\/claude-code\//;
const NATIVE_RE = /\/\.local\/share\/claude\/|\/\.claude\/local\//;
/** npm 新版对带安装脚本的包会打一段 allowScripts 提示;脚本实际照跑,这里只在进度里补一句说明。 */
const NPM_SCRIPTS_HINT = "install-scripts";

export const KV_CLAUDE_DETECTED = "claude_detected";

export type InstallKind = "none" | "managed" | "npm_global" | "native" | "unknown";
export type JobState = "running" | "done" | "failed";

export interface UpgradeJob {
  state: JobState;
  started_at_ms: number;
  finished_at_ms: number | null;
  lines: string[];
  lines_total: number;
  before_version: string | null;
  after_version: string | null;
  changed: boolean;
  error: string | null;
}

export interface ClaudeInfo {
  found: boolean;
  command: string;
  bin: string | null;
  version: string | null;
  install_kind: InstallKind;
  prefix: string | null;
  job: UpgradeJob | null;
}

/** 落进节点库的探测快照:ClaudeInfo 去掉任务,加上探测时刻。 */
export type ClaudeDetection = Omit<ClaudeInfo, "job"> & { detected_at_ms: number };

/** 一步要跑的进程;写成数据,测试才能替换执行器。 */
export interface ProcessStep {
  label: string;
  file: string;
  args: string[];
  env: NodeJS.ProcessEnv;
}

export interface ProcessResult {
  code: number;
  output: string;
}

export type ProcessRunner = (
  step: ProcessStep,
  onLine: (line: string) => void,
) => Promise<ProcessResult>;

export interface ClaudeInstallerOptions {
  layout: NodeLayout;
  /** 每次现读:gov.configure 改完立即生效。 */
  config: () => NodeConfig;
  /** 探测结果有变化时回调(装配层写进节点库);探测失败不影响这里的工作。 */
  record?: (detection: ClaudeDetection) => void;
  run?: ProcessRunner;
  now?: () => number;
  platform?: NodeJS.Platform;
  /** 守护进程自己的 node:只在目标安装没有自己的 node/npm 时兜底。 */
  execPath?: string;
  env?: NodeJS.ProcessEnv;
  log?: (message: string) => void;
}

function isExecutableFile(path: string): boolean {
  try {
    return statSync(path).isFile() && (accessSync(path, constants.X_OK), true);
  } catch {
    return false;
  }
}

/** PATH 上第一个叫这个名字的可执行文件;没有则 undefined。 */
function searchPath(name: string, pathValue: string | undefined): string | undefined {
  for (const dir of (pathValue ?? "").split(delimiter)) {
    if (!dir) continue;
    const candidate = join(dir, name);
    if (isExecutableFile(candidate)) return candidate;
  }
  return undefined;
}

/** 平台自己装的那份的位置。守护进程跑在机器原有的 node 上时,「没装就装」落在这里
 *  (node 目录是别人的,不去动);这个目录不在守护进程 PATH 里,所以解析时显式看它一眼。 */
export function platformClaudeBin(home: string): string {
  return join(home, "claude", "bin", "claude");
}

/** 节点此刻会启动的 claude 在哪:显式配置 → 机器 PATH 上原有的 → 平台自己装的那份。 */
export function resolveClaudeBin(
  command: string,
  env: NodeJS.ProcessEnv = process.env,
  home?: string,
): string | null {
  if (command.includes("/")) return isExecutableFile(command) ? command : null;
  const own = searchPath(command, env.PATH);
  if (own !== undefined) return own;
  if (home === undefined) return null;
  const platform = platformClaudeBin(home);
  return isExecutableFile(platform) ? platform : null;
}

/** 会话启动与体检用的命令,和 resolveClaudeBin 同一套规则:
 *  PATH 上有就原样交出去(照旧由 spawn 按 PATH 找,不改机器原有的行为),
 *  PATH 上没有才落到平台那份的绝对路径。 */
export function launchCommand(
  config: NodeConfig,
  layout: NodeLayout,
  env: NodeJS.ProcessEnv = process.env,
): string {
  const command = config.claude_command ?? DEFAULT_CLAUDE_COMMAND;
  if (command.includes("/") || searchPath(command, env.PATH) !== undefined) return command;
  const platform = platformClaudeBin(layout.home);
  return isExecutableFile(platform) ? platform : command;
}

/** 顺着真实路径认安装方式。prefix 是 npm install -g --prefix 用的那个前缀。 */
export function classifyInstall(bin: string, home: string): { install_kind: Exclude<InstallKind, "none">; prefix: string | null } {
  let real = bin;
  try {
    real = realpathSync(bin);
  } catch {
    // 链接目标已丢:按原路径分类,下面会落到 unknown
  }
  for (const dir of [join(home, "node"), join(home, "claude")]) {
    if (real.startsWith(`${dir}/`)) return { install_kind: "managed", prefix: dir };
  }
  const npm = NPM_GLOBAL_RE.exec(real);
  if (npm?.[1]) return { install_kind: "npm_global", prefix: npm[1] };
  if (NATIVE_RE.test(real)) return { install_kind: "native", prefix: null };
  return { install_kind: "unknown", prefix: null };
}

/** 那份安装原有的 node 与 npm:nvm、/usr/local、平台目录都是 <prefix>/bin/node +
 *  <prefix>/lib/node_modules/npm 的布局。没有就退回机器 PATH 上的 npm,再没有才用守护进程自己的。 */
export function npmToolchain(
  prefix: string,
  env: NodeJS.ProcessEnv,
  fallbackNode: string,
): { file: string; npmCli: string } {
  const cli = join(prefix, "lib", "node_modules", "npm", "bin", "npm-cli.js");
  if (existsSync(cli)) {
    const node = join(prefix, "bin", "node");
    return { file: existsSync(node) ? node : fallbackNode, npmCli: cli };
  }
  const onPath = searchPath("npm", env.PATH);
  if (onPath !== undefined) {
    const npmCli = realpathSync(onPath);
    const node = resolve(dirname(npmCli), "..", "..", "..", "..", "bin", "node");
    return { file: existsSync(node) ? node : fallbackNode, npmCli };
  }
  return {
    file: fallbackNode,
    npmCli: resolve(dirname(fallbackNode), "..", "lib", "node_modules", "npm", "bin", "npm-cli.js"),
  };
}

function parseVersion(text: string): string | null {
  return VERSION_RE.exec(text)?.[1] ?? null;
}

function tail(text: string): string {
  const clean = text.trim();
  return clean.length > ERROR_TAIL_CHARS ? `…${clean.slice(-ERROR_TAIL_CHARS)}` : clean;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 真实执行器:不起 shell,stdout/stderr 逐行回传。 */
export const spawnRunner: ProcessRunner = (step, onLine) =>
  new Promise((resolve, reject) => {
    const child = spawn(step.file, step.args, { env: step.env, stdio: ["ignore", "pipe", "pipe"] });
    const chunks: string[] = [];
    let pending = "";
    const feed = (chunk: Buffer) => {
      const text = chunk.toString("utf8");
      chunks.push(text);
      pending += text;
      const lines = pending.split(/\r?\n/);
      pending = lines.pop() ?? "";
      for (const line of lines) if (line.trim()) onLine(line.trimEnd());
    };
    child.stdout.on("data", feed);
    child.stderr.on("data", feed);
    child.on("error", reject);
    child.on("close", (code) => {
      if (pending.trim()) onLine(pending.trimEnd());
      resolve({ code: code ?? 1, output: chunks.join("") });
    });
  });

interface Plan {
  step: ProcessStep;
}

export class ClaudeInstaller {
  private readonly options: ClaudeInstallerOptions;
  private readonly run: ProcessRunner;
  private job: UpgradeJob | null = null;
  private recorded = "";

  constructor(options: ClaudeInstallerOptions) {
    this.options = options;
    this.run = options.run ?? spawnRunner;
  }

  private command(): string {
    return this.options.config().claude_command ?? DEFAULT_CLAUDE_COMMAND;
  }

  private versionOf(bin: string): Promise<string | null> {
    return this.run(
      { label: "claude --version", file: bin, args: ["--version"], env: this.options.env ?? process.env },
      () => {},
    ).then((result) => (result.code === 0 ? parseVersion(result.output) : null));
  }

  /** 节点当下会启动的 claude 是哪一个、什么版本、装在哪;job 是最近一次安装/升级任务。
   *  结果有变化时交给 record(装配层写进节点库)。 */
  async inspect(): Promise<ClaudeInfo> {
    const command = this.command();
    const bin = resolveClaudeBin(command, this.options.env, this.options.layout.home);
    const job = this.job;
    let info: ClaudeInfo;
    if (bin === null) {
      info = { found: false, command, bin: null, version: null, install_kind: "none", prefix: null, job };
    } else {
      const { install_kind, prefix } = classifyInstall(bin, this.options.layout.home);
      info = { found: true, command, bin, version: await this.versionOf(bin), install_kind, prefix, job };
    }
    this.record(info);
    return info;
  }

  private record(info: ClaudeInfo): void {
    const { job: _job, ...detection } = info;
    const key = JSON.stringify(detection);
    if (key === this.recorded) return;
    this.recorded = key;
    try {
      this.options.record?.({ ...detection, detected_at_ms: (this.options.now ?? Date.now)() });
    } catch (error) {
      this.options.log?.(`claude detection not recorded: ${errorMessage(error)}`);
    }
  }

  /** 开始安装/升级并立刻返回(任务在后台跑,进度与结果经 inspect().job 读)。
   *  已有任务在跑时直接返回它:重复点击、控制面重连都不会起第二个 npm。 */
  async upgrade(): Promise<ClaudeInfo> {
    if (this.job?.state !== "running") {
      const before = await this.inspect();
      const job: UpgradeJob = {
        state: "running",
        started_at_ms: (this.options.now ?? Date.now)(),
        finished_at_ms: null,
        lines: [],
        lines_total: 0,
        before_version: before.version,
        after_version: null,
        changed: false,
        error: null,
      };
      this.job = job;
      void this.execute(before, job);
    }
    return this.inspect();
  }

  private async execute(before: ClaudeInfo, job: UpgradeJob): Promise<void> {
    const note = (line: string) => {
      job.lines_total += 1;
      job.lines.push(line);
      if (job.lines.length > MAX_LINES) job.lines.splice(0, job.lines.length - MAX_LINES);
    };
    try {
      const plan = this.plan(before);
      if ("error" in plan) throw new Error(plan.error);
      note(`$ ${[plan.step.file, ...plan.step.args].join(" ")}`);
      const result = await this.run(plan.step, note);
      if (result.code !== 0) throw new Error(`退出码 ${result.code}:${tail(result.output) || "(无输出)"}`);
      const after = await this.inspect();
      job.after_version = after.version;
      if (!after.found || after.version === null) {
        throw new Error("安装后仍找不到可用的 claude(路径未生效或 --version 读不到版本)");
      }
      job.changed = before.version !== after.version;
      job.state = "done";
      note(job.changed ? `完成:${before.version ?? "未安装"} → ${after.version}` : `已是最新(${after.version}),无需改动`);
      if (job.lines.some((line) => line.includes(NPM_SCRIPTS_HINT))) {
        note(`(npm 的 ${NPM_SCRIPTS_HINT} 提示无需处理:安装后已回读到版本 ${after.version})`);
      }
    } catch (error) {
      job.state = "failed";
      job.error = errorMessage(error);
      note(`失败:${job.error}`);
      this.options.log?.(`claude upgrade failed: ${job.error}`);
    } finally {
      job.finished_at_ms = (this.options.now ?? Date.now)();
    }
  }

  private plan(info: ClaudeInfo): Plan | { error: string } {
    const { layout } = this.options;
    const env = this.options.env ?? process.env;
    if ((this.options.platform ?? process.platform) === "win32") return { error: "暂不支持 Windows 节点,请在机器上手动安装" };
    if (!info.found) {
      if (info.command !== DEFAULT_CLAUDE_COMMAND) {
        return { error: `节点配置的 claude_command 不存在:${info.command}。请修正该配置,或删除它后改用平台安装` };
      }
      const nodeBin = this.options.execPath ?? process.execPath;
      const managedNodeBin = join(layout.home, "node", "bin");
      const onManagedNode = existsSync(managedNodeBin) && samePath(dirname(nodeBin), managedNodeBin);
      // 守护进程跑在平台 node 上:node 目录本就在 PATH 首位,装进去即被找到;
      // 跑在机器原有的 node 上:装到平台自己的目录,不去动别人的全局目录(解析时会显式看它)
      const prefix = onManagedNode ? join(layout.home, "node") : join(layout.home, "claude");
      return { step: this.npmStep(`npm install -g ${PACKAGE}@latest`, prefix, env, nodeBin) };
    }
    if (info.install_kind === "managed" || info.install_kind === "npm_global") {
      const prefix = info.prefix;
      if (!prefix) return { error: `认不出 ${info.bin} 的安装前缀,未做改动` };
      try {
        accessSync(prefix, constants.W_OK);
      } catch {
        return { error: `对 ${prefix} 没有写权限。请在该机器上手动执行:npm install -g ${PACKAGE}@latest(必要时 sudo)` };
      }
      return { step: this.npmStep(`npm install -g ${PACKAGE}@latest --prefix ${prefix}`, prefix, env, this.options.execPath ?? process.execPath) };
    }
    if (info.install_kind === "native") {
      return { step: { label: "claude update", file: info.bin ?? "claude", args: ["update"], env } };
    }
    return {
      error: `认不出 ${info.bin} 的安装方式,未做改动。请在该机器上手动升级;若是 npm 全局或官方安装器装的,确认 ${info.bin} 指向其真实文件`,
    };
  }

  private npmStep(label: string, prefix: string, env: NodeJS.ProcessEnv, fallbackNode: string): ProcessStep {
    const chain = npmToolchain(prefix, env, fallbackNode);
    return {
      label,
      // 用那份安装原有的 node 跑它原有的 npm,前缀就是它原来的位置
      file: chain.file,
      args: [
        chain.npmCli, "install", "-g", `${PACKAGE}@latest`,
        "--prefix", prefix, "--no-fund", "--no-audit", "--loglevel=warn",
      ],
      env: { ...env, PATH: `${join(prefix, "bin")}:${env.PATH ?? ""}` },
    };
  }
}

function samePath(a: string, b: string): boolean {
  try {
    return realpathSync(a) === realpathSync(b);
  } catch {
    return a === b;
  }
}
