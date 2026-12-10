import { spawn } from "node:child_process";
import { statSync } from "node:fs";
import type { z } from "zod";
import { GIT_ALLOWED_SUBCOMMANDS, type GitRunParamsSchema, type GitRunResultSchema } from "@ogw/open-workd-protocol";
import { JSONRPC_INTERNAL_ERROR, JSONRPC_INVALID_PARAMS, RpcError } from "../link/rpc-error.ts";
import type { PathGuard } from "./path-guard.ts";

type GitRunParams = z.infer<typeof GitRunParamsSchema>;
type GitRunResult = z.infer<typeof GitRunResultSchema>;

export const GIT_DEFAULT_TIMEOUT_MS = 60_000;
// Upper bound for a caller-supplied timeout: fetch/push over a slow link needs minutes, never hours.
export const GIT_MAX_TIMEOUT_MS = 600_000;
export const GIT_OUTPUT_MAX_BYTES = 8 * 1024 * 1024;
const OPTION_TERMINATOR = "--";
const PUSH = "push";
const SET_UPSTREAM = "-u";
const MIN_LONG_OPTION_PREFIX = 3;
// Long options that make git run a program named by the caller. git accepts unambiguous prefixes, so the
// check is prefix-based: `--upload` must not slip past a literal `--upload-pack` comparison.
const COMMAND_RUNNING_LONG_OPTIONS = ["--exec", "--upload-pack", "--receive-pack", "--config", "--output"] as const;
// Same trust boundary as the control plane's own subprocess: no ext:: / fd:: transports, no prompts.
const GIT_ALLOW_PROTOCOL = "file:git:http:https:ssh";

/** Why an argument list is refused, or undefined when it is acceptable. Everything after `--` is pathspec. */
export function rejectGitArgs(args: string[]): string | undefined {
  const subcommand = args[0];
  if (subcommand === undefined) return "git.run needs a subcommand";
  if (!(GIT_ALLOWED_SUBCOMMANDS as readonly string[]).includes(subcommand)) return `git subcommand not allowed: ${subcommand}`;
  for (const arg of args.slice(1)) {
    if (arg === OPTION_TERMINATOR) return undefined;
    if (arg.includes("\0")) return "git argument contains NUL";
    // -c overrides arbitrary config (core.sshCommand, core.hooksPath, ...); -u is --upload-pack for fetch/clone/ls-remote.
    if (arg.startsWith("-c")) return `git option not allowed: ${arg}`;
    if (arg.startsWith("-u") && !(subcommand === PUSH && arg === SET_UPSTREAM)) return `git option not allowed: ${arg}`;
    if (arg.startsWith("--")) {
      const name = arg.split("=", 1)[0] as string;
      const dangerous = name.length >= MIN_LONG_OPTION_PREFIX && COMMAND_RUNNING_LONG_OPTIONS.some((option) => option.startsWith(name));
      if (dangerous) return `git option not allowed: ${name}`;
    }
  }
  return undefined;
}

function gitEnv(): NodeJS.ProcessEnv {
  return {
    ...process.env,
    GIT_TERMINAL_PROMPT: "0",
    GIT_ALLOW_PROTOCOL,
    // Replaces the `-c core.quotepath=false` the control plane used locally (that flag is refused here): non-ASCII
    // paths stay readable instead of being octal-escaped.
    GIT_CONFIG_COUNT: "1",
    GIT_CONFIG_KEY_0: "core.quotepath",
    GIT_CONFIG_VALUE_0: "false",
  };
}

export class GitRunner {
  private readonly guard: PathGuard;

  constructor(guard: PathGuard) {
    this.guard = guard;
  }

  async run(params: GitRunParams): Promise<GitRunResult> {
    const refusal = rejectGitArgs(params.args);
    if (refusal) throw new RpcError(JSONRPC_INVALID_PARAMS, refusal);
    const cwd = this.guard.resolveInside(params.cwd);
    try {
      if (!statSync(cwd).isDirectory()) throw new RpcError(JSONRPC_INVALID_PARAMS, `not a directory: ${params.cwd}`);
    } catch (error) {
      if (error instanceof RpcError) throw error;
      throw new RpcError(JSONRPC_INVALID_PARAMS, `no such directory: ${params.cwd}`);
    }
    const timeoutMs = Math.min(params.timeout_ms ?? GIT_DEFAULT_TIMEOUT_MS, GIT_MAX_TIMEOUT_MS);
    const subcommand = params.args[0] as string;
    return new Promise<GitRunResult>((resolve, reject) => {
      const child = spawn("git", params.args, { cwd, env: gitEnv(), stdio: ["ignore", "pipe", "pipe"] });
      const out: Buffer[] = [];
      const err: Buffer[] = [];
      let size = 0;
      let failure: RpcError | undefined;
      const abort = (reason: RpcError): void => {
        failure ??= reason;
        child.kill("SIGKILL");
      };
      const collect = (sink: Buffer[]) => (chunk: Buffer): void => {
        size += chunk.length;
        if (size > GIT_OUTPUT_MAX_BYTES) {
          abort(new RpcError(JSONRPC_INTERNAL_ERROR, `git ${subcommand} output exceeds ${GIT_OUTPUT_MAX_BYTES} bytes`));
          return;
        }
        sink.push(chunk);
      };
      child.stdout.on("data", collect(out));
      child.stderr.on("data", collect(err));
      const timer = setTimeout(() => abort(new RpcError(JSONRPC_INTERNAL_ERROR, `git ${subcommand} timed out after ${timeoutMs}ms`)), timeoutMs);
      child.on("error", (error) => {
        clearTimeout(timer);
        reject(new RpcError(JSONRPC_INTERNAL_ERROR, `cannot start git: ${error.message}`));
      });
      child.on("close", (code) => {
        clearTimeout(timer);
        if (failure) {
          reject(failure);
          return;
        }
        resolve({ code: code ?? -1, stdout: Buffer.concat(out).toString("utf8"), stderr: Buffer.concat(err).toString("utf8") });
      });
    });
  }
}
