#!/usr/bin/env node
import { readFileSync } from "node:fs";
import { runDoctorCommand } from "./doctor/command.ts";

const EXIT_USAGE = 2;
const USAGE = "usage: open-workd <command>\n\ncommands:\n  version    print the open-workd version\n  doctor     assess whether this machine can be taken over [--server URL] [--work-dir PATH] [--json]\n";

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
await handler(process.argv.slice(3));
