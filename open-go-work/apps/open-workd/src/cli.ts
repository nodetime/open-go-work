#!/usr/bin/env node
import { readFileSync } from "node:fs";
import { runDoctorCommand } from "./doctor/command.ts";
import { runEnrollCommand } from "./identity/enroll.ts";
import { guardOutputStreams, runInstallCommand } from "./install/command.ts";
import { runResetCommand, runStatusCommand } from "./identity/status.ts";
import { runRunCommand } from "./link/run-command.ts";
import { EXIT_SCHEMA_REFUSED, SchemaRefusedError } from "./store/migrate.ts";

const EXIT_USAGE = 2;
const USAGE = "usage: open-workd <command>\n\ncommands:\n  version    print the open-workd version\n  doctor     assess whether this machine can be taken over [--server URL] [--work-dir PATH] [--json]\n  enroll     register this node --server URL --token TOKEN --name NAME [--work-dir PATH] [--label local|remote]\n  install    unpack-time installer used by the control plane's one-click enrollment: --server URL --name NAME --node-bin PATH [--label] [--work-dir] [--supervisor] (token on stdin)\n  run        keep the control link to the server open\n             exit codes: 0 disconnect/revoke/signal, 1 not enrolled, 3 rejected, 4 replaced by newer instance, 5 protocol version incompatible, 6 node DB refused (schema newer than this program can write, or unshipped legacy layout)\n  status     show node identity, assessment and stream cursors\n  reset      delete the local node identity --yes\n";

function readVersion(): string {
  const manifest = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")) as {
    version: string;
  };
  return manifest.version;
}

// Map, not a plain object: "constructor" etc. must not resolve to inherited functions.
const COMMANDS = new Map<string, (args: string[]) => void | Promise<void>>([
  [
    "version",
    () => {
      console.log(readVersion());
    },
  ],
  [
    "enroll",
    async (args) => {
      process.exitCode = await runEnrollCommand(args);
    },
  ],
  [
    "install",
    async (args) => {
      // 控制面经 SSH 跑本命令:连接断了也要把注册之后的步骤做完
      guardOutputStreams();
      process.exitCode = await runInstallCommand(args);
    },
  ],
  [
    "run",
    async (args) => {
      process.exitCode = await runRunCommand(args, {
        onReady: (stop) => {
          process.once("SIGINT", stop);
          process.once("SIGTERM", stop);
        },
      });
    },
  ],
  [
    "status",
    (args) => {
      process.exitCode = runStatusCommand(args);
    },
  ],
  [
    "reset",
    (args) => {
      process.exitCode = runResetCommand(args);
    },
  ],
  [
    "doctor",
    async (args) => {
      process.exitCode = await runDoctorCommand(args);
    },
  ],
]);

const handler = COMMANDS.get(process.argv[2] ?? "");
if (!handler) {
  process.stderr.write(USAGE);
  process.exit(EXIT_USAGE);
}
try {
  await handler(process.argv.slice(3));
} catch (error) {
  // Every command opens the node DB; a refused schema (newer write floor, legacy dev layout) needs operator action, not a crash.
  if (!(error instanceof SchemaRefusedError)) throw error;
  process.stderr.write(`${error.message}\n`);
  process.exitCode = EXIT_SCHEMA_REFUSED;
}
