import { spawn } from "node:child_process";
import { accessSync, constants, existsSync, realpathSync, statSync } from "node:fs";
import { delimiter, dirname, join } from "node:path";
import { DEFAULT_CLAUDE_COMMAND, mergeConfig, type NodeConfig } from "../link/node-config.ts";
import type { NodeLayout } from "../paths.ts";

/** Claude Code 的查找、安装与升级,全部在节点上做(2026-12-12)。
 *
 * 「会启动哪个 claude」由节点本机决定:`claude_command` 配置,否则按守护进程自己的 PATH 查找
 * (见 launch.ts)。控制面读不到这份配置,所以由节点按同一规则解析并就地升级:
 *   - 没装:装进平台目录(~/.open-workd 下),不改系统环境;守护进程若跑在用户自己的 node 上,
 *     装到 ~/.open-workd/claude 并把 claude_command 指过去(该目录不在守护进程 PATH 里)。
 *   - 已装(npm 全局,含平台目录):用原前缀原地升级,沿用原路径。
 *   - 已装(官方原生安装器):claude update。
 *   - 已装但认不出安装方式:不动,报出来——装第二份只会让「升级了 A、启动的是 B」。 */
const PACKAGE = "@anthropic-ai/claude-code";
const MAX_LINES = 200;
const ERROR_TAIL_CHARS = 400;
const VERSION_RE = /(\d+\.\d+\.\d+)/;
// 懒匹配:前缀止于最近的 node_modules(含可选的 /lib 一段),不把 /lib 吃进前缀
const NPM_GLOBAL_RE = /^(.*?)(?:\/lib)?\/node_modules\/@anthropic-ai\/claude-code\//;
const NATIVE_RE = /\/\.local\/share\/claude\/|\/\.claude\/local\//;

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
  /** 每次现读:gov.configure / 本模块写入后立即生效。 */
  config: () => NodeConfig;
  /** 落盘 claude_command(缺省 mergeConfig,原子写)。 */
  setClaudeCommand?: (command: string) => void;
  run?: ProcessRunner;
  now?: () => number;
  platform?: NodeJS.Platform;
  /** 守护进程自己的 node:装 CC 用的 npm 就在它旁边。 */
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

/** 与会话启动同一规则:命令含路径就只认它,否则按 env.PATH 逐目录找可执行文件。 */
export function resolveClaudeBin(command: string, env: NodeJS.ProcessEnv = process.env): string | null {
  if (command.includes("/")) return isExecutableFile(command) ? command : null;
  for (const dir of (env.PATH ?? "").split(delimiter)) {
    if (!dir) continue;
    const candidate = join(dir, command);
    if (isExecutableFile(candidate)) return candidate;
  }
  return null;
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
  /** 成功后要落盘的 claude_command(仅「装到守护进程 PATH 之外的目录」时)。 */
  claudeCommand?: string;
}

export class ClaudeInstaller {
  private readonly options: ClaudeInstallerOptions;
  private readonly run: ProcessRunner;
  private job: UpgradeJob | null = null;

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

  /** 节点当下会启动的 claude 是哪一个、什么版本、装在哪;job 是最近一次安装/升级任务。 */
  async inspect(): Promise<ClaudeInfo> {
    const command = this.command();
    const bin = resolveClaudeBin(command, this.options.env);
    const job = this.job;
    if (bin === null) {
      return { found: false, command, bin: null, version: null, install_kind: "none", prefix: null, job };
    }
    const { install_kind, prefix } = classifyInstall(bin, this.options.layout.home);
    return { found: true, command, bin, version: await this.versionOf(bin), install_kind, prefix, job };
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
      note(`$ ${[plan.step.label, ...plan.step.args].join(" ")}`);
      const result = await this.run(plan.step, note);
      if (result.code !== 0) throw new Error(`退出码 ${result.code}:${tail(result.output) || "(无输出)"}`);
      if (plan.claudeCommand) (this.options.setClaudeCommand ?? ((command) => void mergeConfig(this.options.layout, { claude_command: command })))(plan.claudeCommand);
      const after = await this.inspect();
      job.after_version = after.version;
      if (!after.found || after.version === null) {
        throw new Error("安装后仍找不到可用的 claude(路径未生效或 --version 读不到版本)");
      }
      job.changed = before.version !== after.version;
      job.state = "done";
      note(job.changed ? `完成:${before.version ?? "未安装"} → ${after.version}` : `已是最新(${after.version}),无需改动`);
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
      // 守护进程跑在平台 node 上:node 目录在 PATH 首位,装进去即生效;否则装到独立目录并显式指向它
      const prefix = onManagedNode ? join(layout.home, "node") : join(layout.home, "claude");
      return {
        step: this.npmStep(`npm install -g ${PACKAGE}@latest`, prefix, nodeBin, env),
        ...(onManagedNode ? {} : { claudeCommand: join(prefix, "bin", "claude") }),
      };
    }
    if (info.install_kind === "managed" || info.install_kind === "npm_global") {
      const prefix = info.prefix;
      if (!prefix) return { error: `认不出 ${info.bin} 的安装前缀,未做改动` };
      try {
        accessSync(prefix, constants.W_OK);
      } catch {
        return { error: `对 ${prefix} 没有写权限。请在该机器上手动执行:npm install -g ${PACKAGE}@latest(必要时 sudo)` };
      }
      return { step: this.npmStep(`npm install -g ${PACKAGE}@latest --prefix ${prefix}`, prefix, this.options.execPath ?? process.execPath, env) };
    }
    if (info.install_kind === "native") {
      return { step: { label: "claude update", file: info.bin ?? "claude", args: ["update"], env } };
    }
    return {
      error: `认不出 ${info.bin} 的安装方式,未做改动。请在该机器上手动升级;若是 npm 全局或官方安装器装的,确认 ${info.bin} 指向其真实文件`,
    };
  }

  private npmStep(label: string, prefix: string, node: string, env: NodeJS.ProcessEnv): ProcessStep {
    const npmCli = join(dirname(node), "..", "lib", "node_modules", "npm", "bin", "npm-cli.js");
    const args = ["install", "-g", `${PACKAGE}@latest`, "--prefix", prefix, "--no-fund", "--no-audit", "--loglevel=warn"];
    return {
      label,
      // 用守护进程自己的 node 跑 npm:不依赖 PATH 上是哪个 npm,前缀也不会串
      ...(existsSync(npmCli) ? { file: node, args: [npmCli, ...args] } : { file: "npm", args }),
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
