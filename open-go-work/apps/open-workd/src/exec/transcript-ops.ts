import { closeSync, copyFileSync, existsSync, lstatSync, openSync, readdirSync, readSync, rmSync, statSync, truncateSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { z } from "zod";
import {
  ERROR_CODES,
  FS_READ_MAX_BYTES,
  TRANSCRIPT_LIST_MAX_FILES,
  type TranscriptFileSchema,
  type TranscriptListParamsSchema,
  type TranscriptReadParamsSchema,
  type TranscriptTruncateParamsSchema,
} from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../link/rpc-error.ts";
import { guarded } from "./fs-ops.ts";
import type { PathGuard } from "./path-guard.ts";

type TranscriptFile = z.infer<typeof TranscriptFileSchema>;
type ListParams = z.infer<typeof TranscriptListParamsSchema>;
type ReadParams = z.infer<typeof TranscriptReadParamsSchema>;
type TruncateParams = z.infer<typeof TranscriptTruncateParamsSchema>;

const PROJECTS_DIRNAME = "projects";
const MAIN_SUFFIX = ".jsonl";
const ARTIFACT_SUFFIXES = [".jsonl", ".json"];
// Claude Code names a cwd's transcript dir by replacing every non-alphanumeric character with '-'.
const NON_ALNUM = /[^A-Za-z0-9]/g;
// Same rule as TRANSCRIPT_REL_PATTERN's segments: names that can't travel in the protocol are skipped.
const SAFE_SEGMENT = /^[A-Za-z0-9_][A-Za-z0-9._-]*$/;
const BACKUP_PREFIX = ".rewind-";
const BACKUP_SUFFIX = ".bak";
const BACKUPS_KEPT = 3;
const MS_PER_SECOND = 1000;
// The control plane's rewind writes one newline when nothing is kept; resume behaviour on a 0-byte file is unverified.
const EMPTY_TRANSCRIPT = "\n";

export function defaultClaudeConfigDir(env: NodeJS.ProcessEnv = process.env): string {
  return env.CLAUDE_CONFIG_DIR || join(homedir(), ".claude");
}

function invalid(message: string): RpcError {
  return new RpcError(JSONRPC_INVALID_PARAMS, message);
}

function isRegularFile(path: string): boolean {
  try {
    return lstatSync(path).isFile();
  } catch {
    return false;
  }
}

function isRealDirectory(path: string): boolean {
  try {
    return lstatSync(path).isDirectory();
  } catch {
    return false;
  }
}

/**
 * Claude Code's own transcripts for one session: `<config>/projects/<dir>/<sid>.jsonl` plus the
 * `<sid>/` directory (subagent transcripts, workflow journals). They live outside the work dirs, so
 * PathGuard can't vouch for them; instead the control plane only names a cwd (which must be inside the
 * work dirs) and a session id (a UUID), and the node builds every path itself. Symlinks are never followed.
 */
export class TranscriptOps {
  private readonly guard: PathGuard;
  private readonly configDir: () => string;

  constructor(guard: PathGuard, configDir: () => string = () => defaultClaudeConfigDir()) {
    this.guard = guard;
    this.configDir = configDir;
  }

  /** The session's project dir, or undefined when this node has no transcript for it. */
  private projectDir(cwd: string, sessionId: string): string | undefined {
    const real = this.guard.resolveInside(cwd);
    const root = join(this.configDir(), PROJECTS_DIRNAME);
    const named = [...new Set([real, cwd].map((dir) => dir.replace(NON_ALNUM, "-")))];
    for (const name of named) {
      const dir = join(root, name);
      if (existsSync(join(dir, sessionId + MAIN_SUFFIX)) || existsSync(join(dir, sessionId))) return dir;
    }
    // A Claude Code release that renames project dirs must not lose transcripts: session ids are UUIDs.
    let names: string[];
    try {
      names = readdirSync(root);
    } catch {
      return undefined;
    }
    return names.map((name) => join(root, name)).find((dir) => isRegularFile(join(dir, sessionId + MAIN_SUFFIX)));
  }

  private requireProjectDir(cwd: string, sessionId: string): string {
    const dir = this.projectDir(cwd, sessionId);
    if (dir === undefined) throw invalid(`no transcript for session ${sessionId}`);
    return dir;
  }

  list(params: ListParams): { files: TranscriptFile[]; truncated: boolean } {
    const dir = this.projectDir(params.cwd, params.session_id);
    if (dir === undefined) return { files: [], truncated: false };
    const files: TranscriptFile[] = [];
    let truncated = false;
    const add = (path: string, rel: string): void => {
      if (files.length >= TRANSCRIPT_LIST_MAX_FILES) {
        truncated = true;
        return;
      }
      const stats = statSync(path);
      files.push({ rel, size: stats.size, mtime_ms: Math.floor(stats.mtimeMs) });
    };
    const main = join(dir, params.session_id + MAIN_SUFFIX);
    if (isRegularFile(main)) add(main, params.session_id + MAIN_SUFFIX);
    const walk = (abs: string, rel: string): void => {
      let entries;
      try {
        entries = readdirSync(abs, { withFileTypes: true });
      } catch {
        return;
      }
      for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
        if (!SAFE_SEGMENT.test(entry.name)) continue;
        const childAbs = join(abs, entry.name);
        const childRel = `${rel}/${entry.name}`;
        if (entry.isDirectory()) walk(childAbs, childRel);
        else if (entry.isFile() && ARTIFACT_SUFFIXES.some((suffix) => entry.name.endsWith(suffix))) add(childAbs, childRel);
      }
    };
    const sessionDir = join(dir, params.session_id);
    if (isRealDirectory(sessionDir)) walk(sessionDir, params.session_id);
    return { files, truncated };
  }

  read(params: ReadParams): { data_base64: string; total_size: number } {
    const isMain = params.rel === params.session_id + MAIN_SUFFIX;
    if (!isMain && !params.rel.startsWith(`${params.session_id}/`)) {
      throw invalid(`rel is outside session ${params.session_id}: ${params.rel}`);
    }
    const dir = this.requireProjectDir(params.cwd, params.session_id);
    return guarded(params.rel, () => {
      // lstat every component, not just the last: a symlink planted anywhere in the session area must
      // not be followed out of it.
      let path = dir;
      for (const segment of params.rel.split("/")) {
        path = join(path, segment);
        if (lstatSync(path).isSymbolicLink()) throw invalid(`refusing to follow a symlink: ${params.rel}`);
      }
      if (!lstatSync(path).isFile()) throw invalid(`not a regular file: ${params.rel}`);
      const total = statSync(path).size;
      const length = Math.min(params.length, FS_READ_MAX_BYTES, Math.max(0, total - params.offset));
      const buffer = Buffer.alloc(length);
      const fd = openSync(path, "r");
      try {
        const read = readSync(fd, buffer, 0, length, params.offset);
        return { data_base64: buffer.subarray(0, read).toString("base64"), total_size: total };
      } finally {
        closeSync(fd);
      }
    });
  }

  /** Cut the main transcript to `length` bytes, only if nothing was written since the caller measured it. */
  truncate(params: TruncateParams): { ok: true } {
    const dir = this.requireProjectDir(params.cwd, params.session_id);
    const path = join(dir, params.session_id + MAIN_SUFFIX);
    return guarded(path, () => {
      if (!lstatSync(path).isFile()) throw invalid(`not a regular file: ${params.session_id}${MAIN_SUFFIX}`);
      const size = statSync(path).size;
      if (size !== params.expected_size) {
        throw new RpcError(ERROR_CODES.transcriptChanged, `transcript is ${size} bytes, expected ${params.expected_size}`);
      }
      if (params.length > size) throw invalid(`length ${params.length} is beyond the end (${size})`);
      this.backup(dir, params.session_id, path);
      if (params.length === 0) writeFileSync(path, EMPTY_TRANSCRIPT);
      else truncateSync(path, params.length);
      return { ok: true };
    });
  }

  /** Same naming and retention as the control plane's local rewind: `<sid>.rewind-<epoch s>.bak`, newest 3 kept. */
  private backup(dir: string, sessionId: string, path: string): void {
    const prefix = sessionId + BACKUP_PREFIX;
    copyFileSync(path, join(dir, `${prefix}${Math.floor(Date.now() / MS_PER_SECOND)}${BACKUP_SUFFIX}`));
    const stampOf = (name: string): number => Number(name.slice(prefix.length, -BACKUP_SUFFIX.length));
    const backups = readdirSync(dir)
      .filter((name) => name.startsWith(prefix) && name.endsWith(BACKUP_SUFFIX) && Number.isFinite(stampOf(name)))
      .sort((a, b) => stampOf(a) - stampOf(b));
    for (const name of backups.slice(0, Math.max(0, backups.length - BACKUPS_KEPT))) {
      rmSync(join(dir, name), { force: true });
    }
  }
}
