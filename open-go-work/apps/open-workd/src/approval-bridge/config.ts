import { chmodSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { NodeLayout } from "../paths.ts";

const CONFIG_FILE = "approve-mcp.json";
const CONFIG_MODE = 0o600;
const BRIDGE_ENTRY = new URL("./main.ts", import.meta.url).pathname;
export const MCP_SERVER_KEY = "pilot";
export const HOME_ENV = "OPEN_WORKD_HOME";

export function approveMcpConfigPath(layout: NodeLayout): string {
  return join(layout.runDir, CONFIG_FILE);
}

/**
 * Writes the --mcp-config file CC mounts, and returns its path. The bridge holds no credential, so the file
 * only names the interpreter, the entry script and the node home (to find the live tunnel port).
 */
export function writeApproveMcpConfig(layout: NodeLayout): string {
  const path = approveMcpConfigPath(layout);
  const config = {
    mcpServers: { [MCP_SERVER_KEY]: { command: process.execPath, args: [BRIDGE_ENTRY], env: { [HOME_ENV]: layout.home } } },
  };
  const temp = `${path}.tmp`;
  writeFileSync(temp, JSON.stringify(config), { mode: CONFIG_MODE });
  chmodSync(temp, CONFIG_MODE);
  renameSync(temp, path);
  return path;
}
