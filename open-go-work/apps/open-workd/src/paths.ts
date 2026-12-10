import { chmodSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const HOME_ENV = "OPEN_WORKD_HOME";
const DEFAULT_HOME_DIRNAME = ".open-workd";
// Owner-only: the node home holds identity keys and the stream logs.
export const DIR_MODE = 0o700;

export interface NodeLayout {
  home: string;
  configFile: string;
  identityDir: string;
  dbFile: string;
  streamsDir: string;
  runDir: string;
  packsDir: string;
  logsDir: string;
}

export function resolveHome(env: NodeJS.ProcessEnv = process.env): NodeLayout {
  const home = env[HOME_ENV] || join(homedir(), DEFAULT_HOME_DIRNAME);
  return {
    home,
    configFile: join(home, "config.json"),
    identityDir: join(home, "identity"),
    dbFile: join(home, "open-workd.db"),
    streamsDir: join(home, "streams"),
    runDir: join(home, "run"),
    packsDir: join(home, "packs"),
    logsDir: join(home, "logs"),
  };
}

export function ensureLayout(layout: NodeLayout): void {
  for (const dir of [layout.home, layout.identityDir, layout.streamsDir, layout.runDir, layout.packsDir, layout.logsDir]) {
    // mkdir mode is masked by umask and ignored for existing dirs; chmod makes it exact.
    mkdirSync(dir, { recursive: true, mode: DIR_MODE });
    chmodSync(dir, DIR_MODE);
  }
}
