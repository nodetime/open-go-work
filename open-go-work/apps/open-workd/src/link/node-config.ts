import { readFileSync, renameSync, writeFileSync } from "node:fs";
import type { NodeLayout } from "../paths.ts";

export const DEFAULT_MAX_CONCURRENCY = 2;
const CONFIG_FILE_MODE = 0o600;

export interface NodeConfig {
  /** Directory doctor checks as the node work dir; chosen at enroll, updated via gov.configure. */
  work_dir?: string;
  max_concurrency?: number;
  work_dirs?: string[];
  inherit_local_resources?: boolean;
  /** Fixed loopback port for the capability tunnel; absent = pick a free port at startup. */
  tunnel_port?: number;
  /** Executable that starts Claude Code; absent = `claude` resolved through PATH. */
  claude_command?: string;
}

export const DEFAULT_CLAUDE_COMMAND = "claude";

/** Directories fs/pty/git/session may touch: the configured whitelist, else the enroll-time work dir. */
export function effectiveWorkDirs(config: NodeConfig): string[] {
  if (config.work_dirs && config.work_dirs.length > 0) return config.work_dirs;
  return config.work_dir ? [config.work_dir] : [];
}

export function readConfig(layout: NodeLayout): NodeConfig {
  let raw: string;
  try {
    raw = readFileSync(layout.configFile, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
    throw new Error(`cannot read ${layout.configFile}`, { cause: error });
  }
  try {
    return JSON.parse(raw) as NodeConfig;
  } catch (error) {
    throw new Error(`corrupt JSON in ${layout.configFile}`, { cause: error });
  }
}

/** Merges only the fields present in `patch`; temp file + rename so a crash never leaves a half-written config. */
export function mergeConfig(layout: NodeLayout, patch: NodeConfig): NodeConfig {
  const merged: NodeConfig = { ...readConfig(layout), ...patch };
  const temp = `${layout.configFile}.tmp`;
  writeFileSync(temp, `${JSON.stringify(merged, null, 2)}\n`, { mode: CONFIG_FILE_MODE });
  renameSync(temp, layout.configFile);
  return merged;
}
