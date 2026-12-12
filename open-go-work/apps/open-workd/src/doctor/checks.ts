import type { Probe } from "./probe.ts";
import { EXEC_TIMEOUT_MS } from "./probe.ts";

export type CheckLevel = "hard" | "soft";

export interface CheckOutcome {
  ok: boolean;
  detail: string;
  fix?: string;
}

export interface CheckContext {
  probe: Probe;
  /** 会话实际启动的命令(claude_command 配置,否则 PATH 上的 claude):版本要查的就是它。 */
  claudeCommand: string;
  workDir: string;
  server?: string;
  /** One shared GET <server>/health feeds both control_plane and clock. */
  health(): Promise<HealthResult>;
}

export interface CheckDefinition {
  id: string;
  level: CheckLevel;
  run(context: CheckContext): Promise<CheckOutcome>;
}

const MIN_NODE_MAJOR = 24;
const MIN_GLIBC = [2, 28] as const;
const MIN_COMPOSE_MAJOR = 2;
const MIN_CLAUDE = [2, 1] as const;
const MIN_GIT = [2, 0] as const;
const GIB = 1024 ** 3;
const MIN_DISK_BYTES = 10 * GIB;
const MIN_MEMORY_BYTES = 4 * GIB;
const MAX_CLOCK_SKEW_MS = 60_000;
const SUPPORTED_PLATFORMS = new Set(["linux", "darwin"]);
const SUPPORTED_ARCHS = new Set(["x64", "arm64"]);
const SKIPPED_CONTROL_PLANE = "未指定控制面,跳过";
const HEALTH_PATH = "health";

const DOCKER_INSTALL_FIX = "安装 Docker Engine:curl -fsSL https://get.docker.com | sh (需要 sudo,仅提示,不会自动执行)";

function pass(detail: string): CheckOutcome {
  return { ok: true, detail };
}

function failed(detail: string, fix: string): CheckOutcome {
  return { ok: false, detail, fix };
}

function parseVersion(text: string): [number, number] | undefined {
  const match = /(\d+)\.(\d+)/.exec(text);
  return match ? [Number(match[1]), Number(match[2])] : undefined;
}

function atLeast(version: [number, number], minimum: readonly [number, number]): boolean {
  return version[0] > minimum[0] || (version[0] === minimum[0] && version[1] >= minimum[1]);
}

function exec(context: CheckContext, cmd: string, args: string[]) {
  return context.probe.exec(cmd, args, { timeoutMs: EXEC_TIMEOUT_MS });
}

function firstLine(text: string): string {
  return text.trim().split("\n")[0] ?? "";
}

async function checkOs(context: CheckContext): Promise<CheckOutcome> {
  const platform = context.probe.platform();
  const arch = context.probe.arch();
  const label = `${platform}/${arch}`;
  if (!SUPPORTED_PLATFORMS.has(platform) || !SUPPORTED_ARCHS.has(arch)) {
    return failed(`${label} 不受支持`, "仅支持 Linux 或 macOS,且架构为 x64 / arm64");
  }
  if (platform !== "linux") return pass(label);

  const ldd = await exec(context, "ldd", ["--version"]);
  const output = `${ldd.stdout}\n${ldd.stderr}`;
  if (/musl/i.test(output)) {
    return failed(`${label},检测到 musl libc`, "需要 glibc >= 2.28 的发行版(如 Debian / Ubuntu),Alpine 不支持");
  }
  const version = parseVersion(firstLine(ldd.stdout).replace(/^.*\)\s*/, ""));
  if (!version) return failed(`${label},无法识别 glibc 版本`, "确认 ldd --version 可用且 glibc >= 2.28");
  if (!atLeast(version, MIN_GLIBC)) {
    return failed(`${label},glibc ${version.join(".")}`, "升级操作系统,需要 glibc >= 2.28");
  }
  return pass(`${label},glibc ${version.join(".")}`);
}

async function checkNode(context: CheckContext): Promise<CheckOutcome> {
  const version = context.probe.nodeVersion();
  const major = Number(version.split(".")[0]);
  if (major >= MIN_NODE_MAJOR) return pass(`Node ${version}`);
  return failed(`Node ${version},需要 >= ${MIN_NODE_MAJOR}`, "用 nvm 安装 Node 24:nvm install 24 && nvm use 24");
}

async function checkDocker(context: CheckContext): Promise<CheckOutcome> {
  const result = await exec(context, "docker", ["version", "--format", "json"]);
  if (result.code !== 0) {
    return failed("docker 不可用或 daemon 无法连接", `${DOCKER_INSTALL_FIX};已安装则确认 daemon 已启动`);
  }
  let hasServer = false;
  try {
    hasServer = Boolean((JSON.parse(result.stdout) as { Server?: unknown }).Server);
  } catch {
    hasServer = false;
  }
  if (!hasServer) return failed("docker version 未返回 Server 信息,daemon 未连接", "启动 Docker daemon 后重试");
  return pass("Docker daemon 可连接");
}

async function checkCompose(context: CheckContext): Promise<CheckOutcome> {
  const result = await exec(context, "docker", ["compose", "version"]);
  const version = result.code === 0 ? parseVersion(result.stdout) : undefined;
  if (version && version[0] >= MIN_COMPOSE_MAJOR) return pass(`Compose ${version.join(".")}`);
  return failed("缺少 Docker Compose v2(docker compose 子命令)", "安装 docker-compose-plugin(需要 sudo,仅提示):sudo apt-get install docker-compose-plugin");
}

async function checkDockerPermission(context: CheckContext): Promise<CheckOutcome> {
  const result = await exec(context, "docker", ["info"]);
  if (result.code === 0) return pass("当前用户无需 sudo 可运行 docker info");
  return failed("当前用户无法运行 docker info", "将用户加入 docker 组(需要 sudo,仅提示):sudo usermod -aG docker $USER,重新登录后生效;或改用 rootless Docker");
}

export type HealthResult = { reachable: true; status: number; date: string | null } | { reachable: false; reason: string };

// Trailing slash + relative path keeps a --server path prefix (http://h/ogw -> http://h/ogw/health).
export function healthUrl(server: string): URL {
  return new URL(HEALTH_PATH, server.endsWith("/") ? server : `${server}/`);
}

export async function fetchHealth(server: string, fetchImpl: typeof fetch): Promise<HealthResult> {
  try {
    const response = await fetchImpl(healthUrl(server), { signal: AbortSignal.timeout(EXEC_TIMEOUT_MS) });
    return { reachable: true, status: response.status, date: response.headers.get("date") };
  } catch (error) {
    return { reachable: false, reason: error instanceof Error ? error.message : String(error) };
  }
}

async function checkControlPlane(context: CheckContext): Promise<CheckOutcome> {
  if (!context.server) return pass(SKIPPED_CONTROL_PLANE);
  const health = await context.health();
  if (health.reachable) return pass(`控制面可达(HTTP ${health.status})`);
  return failed(`控制面不可达:${health.reason}`, "检查 --server 地址、网络与 TLS 证书是否有效");
}

async function checkClock(context: CheckContext): Promise<CheckOutcome> {
  if (!context.server) return pass(SKIPPED_CONTROL_PLANE);
  const health = await context.health();
  if (!health.reachable) return failed(`无法获取控制面时间:${health.reason}`, "先解决控制面连通问题");
  const remote = health.date ? Date.parse(health.date) : Number.NaN;
  if (Number.isNaN(remote)) return failed("控制面响应缺少有效的 Date 头", "确认控制面经反向代理返回标准 Date 响应头");
  const skewMs = Math.abs(context.probe.now() - remote);
  const detail = `与控制面时钟偏差 ${Math.round(skewMs / 1000)} 秒`;
  if (skewMs < MAX_CLOCK_SKEW_MS) return pass(detail);
  return failed(detail, "同步系统时间(需要 sudo,仅提示):sudo timedatectl set-ntp true");
}

async function checkWorkDir(context: CheckContext): Promise<CheckOutcome> {
  if (await context.probe.access(context.workDir)) return pass(`${context.workDir} 可读写`);
  return failed(`${context.workDir} 不存在或当前用户不可读写`, "创建该目录并确保当前用户有读写权限,或用 --work-dir 指定其他目录");
}

async function checkDockerRootless(context: CheckContext): Promise<CheckOutcome> {
  const result = await exec(context, "docker", ["info", "--format", "{{json .SecurityOptions}}"]);
  let options: unknown = [];
  try {
    options = result.code === 0 ? JSON.parse(result.stdout) : [];
  } catch {
    options = [];
  }
  const rootless = Array.isArray(options) && options.some((option) => String(option).includes("rootless"));
  if (rootless) return pass("Docker 以 rootless 模式运行");
  return failed("Docker 非 rootless 模式(rootful 权限面更大)", "建议改用 rootless Docker:dockerd-rootless-setuptool.sh install(参照 docs/2026-10-20-docker-rootless-ops.md)");
}

/** 完整版本号(主.次.补丁);输出里只有主.次时退回两段。比较仍按主.次,detail 记完整的——
 *  控制面机器页展示的就是它(只记 "2.1" 的话,机器上看不到具体版本)。 */
function fullVersion(text: string): string | undefined {
  return /(\d+\.\d+\.\d+)/.exec(text)?.[1];
}

async function checkVersionedTool(
  context: CheckContext,
  cmd: string,
  minimum: readonly [number, number],
  fix: string,
): Promise<CheckOutcome> {
  const result = await exec(context, cmd, ["--version"]);
  const version = result.code === 0 ? parseVersion(result.stdout) : undefined;
  if (!version) return failed(`未找到 ${cmd}`, fix);
  if (!atLeast(version, minimum)) return failed(`${cmd} ${version.join(".")},需要 >= ${minimum.join(".")}`, fix);
  return pass(`${cmd} ${fullVersion(result.stdout) ?? version.join(".")}`);
}

async function checkDisk(context: CheckContext): Promise<CheckOutcome> {
  const paths = [context.workDir];
  const dockerRoot = await exec(context, "docker", ["info", "--format", "{{.DockerRootDir}}"]);
  const dockerDir = dockerRoot.stdout.trim();
  // Without a reachable daemon there is no Docker data dir to measure; the docker checks already report that.
  if (dockerRoot.code === 0 && dockerDir) paths.push(dockerDir);

  for (const path of paths) {
    let free: number;
    try {
      free = await context.probe.freeBytes(path);
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      return failed(`无法读取 ${path} 的剩余空间:${reason}`, "确认该路径存在且可访问");
    }
    if (free < MIN_DISK_BYTES) {
      return failed(`${path} 剩余 ${(free / GIB).toFixed(1)} GiB,需要 >= 10 GiB`, "清理磁盘或把工作目录 / Docker 数据目录迁到更大的分区");
    }
  }
  return pass(`已检查 ${paths.join("、")},均 >= 10 GiB`);
}

async function checkMemory(context: CheckContext): Promise<CheckOutcome> {
  const total = context.probe.totalMem();
  const detail = `总内存 ${(total / GIB).toFixed(1)} GiB`;
  if (total >= MIN_MEMORY_BYTES) return pass(detail);
  return failed(detail, "建议至少 4 GiB 内存,可增加内存或配置 swap");
}

async function checkSupervisor(context: CheckContext): Promise<CheckOutcome> {
  if (context.probe.platform() === "darwin") return pass("macOS 使用 launchd");
  if (context.probe.username() === "root") {
    // root 的托管是系统级 systemd 单元:不依赖 systemd user,也不需要 linger
    const system = await exec(context, "systemctl", ["is-system-running"]);
    if (/^(running|degraded)$/.test(system.stdout.trim())) return pass("systemd 系统级可用(root)");
    return failed("systemd 系统级不可用(root)", "在使用 systemd 的发行版上运行节点;否则节点只能以后台进程方式运行,机器重启后不会自启");
  }
  const fix = "启用 systemd user 与 linger(需要 sudo,仅提示):sudo loginctl enable-linger $USER";
  const state = await exec(context, "systemctl", ["--user", "is-system-running"]);
  // "degraded" still means the user manager is up; only unreachable/offline states are a problem.
  const running = /^(running|degraded)$/.test(state.stdout.trim());
  if (!running) return failed("systemd user 不可用", fix);
  const linger = await exec(context, "loginctl", ["show-user", context.probe.username(), "-p", "Linger"]);
  if (linger.code !== 0 || !/Linger=yes/.test(linger.stdout)) return failed("systemd user 可用但未开启 linger", fix);
  return pass("systemd user 可用且已开启 linger");
}

async function checkPty(context: CheckContext): Promise<CheckOutcome> {
  const error = await context.probe.ptyLoadError();
  if (error === undefined) return pass("node-pty 可加载,终端可用");
  return failed(`终端不可用(其余功能正常):${error}`, "node-pty 现场编译产物绑定构建机的 glibc,在更旧的系统上无法加载;升级系统,或在远端安装 build-essential 后重装节点");
}

export const CHECKS: CheckDefinition[] = [
  { id: "os", level: "hard", run: checkOs },
  { id: "node", level: "hard", run: checkNode },
  { id: "docker", level: "hard", run: checkDocker },
  { id: "compose", level: "hard", run: checkCompose },
  { id: "docker_permission", level: "hard", run: checkDockerPermission },
  { id: "control_plane", level: "hard", run: checkControlPlane },
  { id: "clock", level: "hard", run: checkClock },
  { id: "work_dir", level: "hard", run: checkWorkDir },
  { id: "docker_rootless", level: "soft", run: checkDockerRootless },
  {
    id: "claude",
    level: "soft",
    run: (context) => checkVersionedTool(context, context.claudeCommand, MIN_CLAUDE, "安装 Claude Code >= 2.1:控制台机器页可一键安装,或 npm install -g @anthropic-ai/claude-code"),
  },
  {
    id: "git",
    level: "soft",
    run: (context) => checkVersionedTool(context, "git", MIN_GIT, "安装 git >= 2.0(需要 sudo,仅提示):sudo apt-get install git"),
  },
  { id: "disk", level: "soft", run: checkDisk },
  { id: "memory", level: "soft", run: checkMemory },
  { id: "supervisor", level: "soft", run: checkSupervisor },
  { id: "pty", level: "soft", run: checkPty },
];

