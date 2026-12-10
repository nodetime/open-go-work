import { readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { NodeLayout } from "../paths.ts";

export const TUNNEL_LOOPBACK_HOST = "127.0.0.1";
const TUNNEL_PORT_FILE = "tunnel-port";
const PORT_FILE_MODE = 0o600;
const MAX_PORT = 65535;

function portFile(layout: NodeLayout): string {
  return join(layout.runDir, TUNNEL_PORT_FILE);
}

/** Records the live listen port in the run dir so other node components (session launcher) can find it. */
export function writeTunnelPort(layout: NodeLayout, port: number): void {
  const temp = `${portFile(layout)}.tmp`;
  writeFileSync(temp, `${port}\n`, { mode: PORT_FILE_MODE });
  renameSync(temp, portFile(layout));
}

export function clearTunnelPort(layout: NodeLayout): void {
  rmSync(portFile(layout), { force: true });
}

/** Base URL of the capability tunnel (http://127.0.0.1:<port>); throws when the tunnel is not listening. */
export function tunnelBaseUrl(layout: NodeLayout): string {
  let raw: string;
  try {
    raw = readFileSync(portFile(layout), "utf8").trim();
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") throw new Error("capability tunnel is not listening", { cause: error });
    throw new Error(`cannot read ${portFile(layout)}`, { cause: error });
  }
  const port = Number(raw);
  if (!Number.isInteger(port) || port < 1 || port > MAX_PORT) throw new Error(`invalid tunnel port in ${portFile(layout)}`);
  return `http://${TUNNEL_LOOPBACK_HOST}:${port}`;
}
