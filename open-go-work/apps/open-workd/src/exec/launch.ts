import { chmodSync, existsSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { ERROR_CODES, type MODEL_SOURCES } from "@ogw/open-workd-protocol";
import { approveMcpConfigPath } from "../approval-bridge/config.ts";
import { RpcError } from "../link/rpc-error.ts";
import { launchCommand } from "./claude-install.ts";
import { type NodeConfig } from "../link/node-config.ts";
import { packDir } from "../packs/store.ts";
import type { NodeLayout } from "../paths.ts";
import { tunnelBaseUrl } from "../tunnel/state.ts";

type ModelSource = (typeof MODEL_SOURCES)[number];

export interface LaunchInput {
  layout: NodeLayout;
  config: NodeConfig;
  /** Already resolved and confined to the work dirs. */
  cwd: string;
  claudeArgs: string[];
  /** Explicit env from the control plane; wins over inherited and project env, but never over the gateway pair. */
  env: Record<string, string>;
  modelSource: ModelSource;
  resumeSessionId?: string;
}

export interface LaunchSpec {
  command: string;
  args: string[];
  env: NodeJS.ProcessEnv;
}

const ANTHROPIC_PREFIX = "ANTHROPIC_";
const ENV_BASE_URL = "ANTHROPIC_BASE_URL";
const ENV_API_KEY = "ANTHROPIC_API_KEY";
const ENV_IS_SANDBOX = "IS_SANDBOX";
const GATEWAY_PATH = "/gateway";
// The tunnel swaps in the real gateway key on the control plane; the node and CC only ever hold this stand-in.
export const TUNNEL_PLACEHOLDER_API_KEY = "sk-open-workd-tunnel-placeholder";
const GATEWAY_SETTINGS_FILE = "cc-gateway-settings.json";
const SETTINGS_MODE = 0o600;
const FLAG_PLUGIN_DIR = "--plugin-dir";
const FLAG_SETTINGS = "--settings";
const FLAG_MCP_CONFIG = "--mcp-config";
const FLAG_RESUME = "--resume";
const FLAG_RESUME_SHORT = "-r";
const TRANSIENT_PACK_ENTRY = /\.(tmp|old)$/;

/** Mirrors the control plane's _root_sandbox_env: root deployments declare the sandbox on CC's behalf. */
function rootSandboxEnv(): Record<string, string> {
  const geteuid = process.geteuid;
  return geteuid !== undefined && geteuid.call(process) === 0 ? { [ENV_IS_SANDBOX]: "1" } : {};
}

/** Mirrors _project_env: scalar values of <cwd>/.claude/settings.json "env"; missing/corrupt file means none. */
export function projectEnv(cwd: string): Record<string, string> {
  let data: unknown;
  try {
    data = JSON.parse(readFileSync(join(cwd, ".claude", "settings.json"), "utf8"));
  } catch {
    // A project without (or with a broken) settings file is the normal case, not an error.
    return {};
  }
  const block = typeof data === "object" && data !== null ? (data as { env?: unknown }).env : undefined;
  if (typeof block !== "object" || block === null) return {};
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(block)) {
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") out[key] = String(value);
  }
  return out;
}

function syncedPackDirs(layout: NodeLayout): string[] {
  if (!existsSync(layout.packsDir)) return [];
  const dirs: string[] = [];
  for (const name of readdirSync(layout.packsDir).sort()) {
    if (TRANSIENT_PACK_ENTRY.test(name)) continue;
    const dir = packDir(layout, name);
    if (statSync(dir, { throwIfNoEntry: false })?.isDirectory()) dirs.push(dir);
  }
  return dirs;
}

/** Atomic 0600 write: the file pins env vars CC reads, so it must never be half-written or world readable. */
function writeGatewaySettings(layout: NodeLayout, baseUrl: string): string {
  const path = join(layout.runDir, GATEWAY_SETTINGS_FILE);
  const content = JSON.stringify({ env: { [ENV_BASE_URL]: baseUrl, [ENV_API_KEY]: TUNNEL_PLACEHOLDER_API_KEY } }, null, 2);
  const temp = `${path}.tmp`;
  writeFileSync(temp, content, { mode: SETTINGS_MODE });
  chmodSync(temp, SETTINGS_MODE);
  renameSync(temp, path);
  return path;
}

export function buildLaunchSpec(input: LaunchInput): LaunchSpec {
  const env: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(process.env)) {
    // Inherited ANTHROPIC_* must never decide which model account runs: subscription means "the machine's own login".
    if (!key.startsWith(ANTHROPIC_PREFIX)) env[key] = value;
  }
  Object.assign(env, rootSandboxEnv(), projectEnv(input.cwd), input.env);

  const args = [...input.claudeArgs];
  if (input.resumeSessionId !== undefined && !args.includes(FLAG_RESUME) && !args.includes(FLAG_RESUME_SHORT)) {
    args.push(FLAG_RESUME, input.resumeSessionId);
  }
  for (const dir of syncedPackDirs(input.layout)) args.push(FLAG_PLUGIN_DIR, dir);
  if (input.modelSource === "gateway") {
    let base: string;
    try {
      base = tunnelBaseUrl(input.layout);
    } catch (error) {
      throw new RpcError(ERROR_CODES.harnessUnavailable, error instanceof Error ? error.message : "capability tunnel is not available");
    }
    const baseUrl = `${base}${GATEWAY_PATH}`;
    env[ENV_BASE_URL] = baseUrl;
    env[ENV_API_KEY] = TUNNEL_PLACEHOLDER_API_KEY;
    // CC also reads ~/.claude/settings.json env; a --settings file with the same keys outranks it.
    args.push(FLAG_SETTINGS, writeGatewaySettings(input.layout, baseUrl));
  }
  const mcpConfig = approveMcpConfigPath(input.layout);
  if (existsSync(mcpConfig) && !args.includes(FLAG_MCP_CONFIG)) args.push(FLAG_MCP_CONFIG, mcpConfig);
  // 和体检、安装/升级同一套解析:显式配置 → 机器 PATH 上原有的 → 平台自己装的那份
  return { command: launchCommand(input.config, input.layout), args, env };
}
