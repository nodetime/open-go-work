#!/usr/bin/env node
// Stand-in for `claude`: prints what it was launched with, echoes each stdin line, exits on stdin EOF.
// FAKE_EXIT sets the exit code, FAKE_HANG keeps it alive until a signal arrives.
import { createInterface } from "node:readline";

const interesting = {};
for (const [key, value] of Object.entries(process.env)) {
  if (key.startsWith("ANTHROPIC_") || ["IS_SANDBOX", "PROJECT_MARK", "EXPLICIT_MARK", "INHERITED_MARK"].includes(key)) {
    interesting[key] = value;
  }
}
console.log(JSON.stringify({ type: "system", argv: process.argv.slice(2), cwd: process.cwd(), env: interesting }));
console.error("fake-claude stderr line");

if (process.env.FAKE_HANG) {
  setInterval(() => undefined, 1000);
} else {
  const lines = createInterface({ input: process.stdin });
  lines.on("line", (line) => console.log(JSON.stringify({ type: "echo", line })));
  lines.on("close", () => process.exit(Number(process.env.FAKE_EXIT ?? 0)));
}
