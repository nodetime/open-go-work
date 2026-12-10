#!/usr/bin/env node
// Entry spawned by CC as a stdio MCP server (see approve-mcp.json). Keep stderr silent: CC mixes it into its log.
import { createInterface } from "node:readline";
import { resolveHome } from "../paths.ts";
import { tunnelBaseUrl } from "../tunnel/state.ts";
import { serve, SESSION_ENV, tunnelHttp } from "./serve.ts";

const layout = resolveHome();
await serve(createInterface({ input: process.stdin }), {
  // Port is read per call: the tunnel may have restarted on another port since CC spawned the bridge.
  http: tunnelHttp(() => tunnelBaseUrl(layout)),
  send: (message) => void process.stdout.write(`${JSON.stringify(message)}\n`),
  sessionId: process.env[SESSION_ENV] ?? "",
});
