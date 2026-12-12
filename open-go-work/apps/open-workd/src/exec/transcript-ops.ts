import { closeSync, constants as fsConstants, copyFileSync, lstatSync, openSync, readdirSync, readSync, rmSync, statSync, truncateSync, writeFileSync } from "node:fs";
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
// <sid>/subagents/workflows/wf_<run>/agent-*.jsonl is four levels deep; anything far deeper isn't Claude Code's.
const MAX_WALK_DEPTH = 8;
const BACKUP_PREFIX = ".rewind-";
const BACKUP_SUFFIX = ".bak";
const BACKUPS_KEPT = 3;
// The control plane's rewind writes one newline when nothing is kept; resume behaviour on a 0-byte file is unverified.
const EMPTY_TRANSCRIPT = "\n";
const NEWLINE = 0x0a;
// The cwd sits on the first conversation row; summary/snapshot rows before it are small. Past this we refuse.
const HEAD_CHUNK_BYTES = 64 * 1024;
const HEAD_SCAN_MAX_BYTES = 4 * 1024 * 1024;
const ABSENT = new Set(["ENOENT", "ENOTDIR"]);

export function defaultClaudeConfigDir(env: NodeJS.ProcessEnv = process.env): string {
  return env.CLAUDE_CONFIG_DIR || join(homedir(), ".claude");
}

function invalid(message: string): RpcError {
  return new RpcError(JSONRPC_INVALID_PARAMS, message);
}

function changed(size: number, expected: number): RpcError {
  return new RpcError(ERROR_CODES.transcriptChanged, `transcript is ${size} bytes, expected ${expected}`);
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

function cwdOf(line: string): string | undefined {
  if (!line.includes('"cwd"')) return undefined;
  try {
    const row: unknown = JSON.parse(line);
    if (typeof row === "object" && row !== null && "cwd" in row && typeof row.cwd === "string" && row.cwd) return row.cwd;
  } catch {
    // A torn or foreign line says nothing about the session; keep scanning.
  }
  return undefined;
}

/** The cwd Claude Code recorded for the session: the first complete row that carries one. */
function recordedCwd(path: string): string | undefined {
  const fd = openSync(path, "r");
  try {
    const chunk = Buffer.alloc(HEAD_CHUNK_BYTES);
    let carry = Buffer.alloc(0);
    for (let offset = 0; offset < HEAD_SCAN_MAX_BYTES; ) {
      const read = readSync(fd, chunk, 0, HEAD_CHUNK_BYTES, offset);
      if (read === 0) return undefined;
      offset += read;
      const data = Buffer.concat([carry, chunk.subarray(0, read)]);
      let start = 0;
      for (let end = data.indexOf(NEWLINE); end !== -1; end = data.indexOf(NEWLINE, start)) {
        const cwd = cwdOf(data.subarray(start, end).toString("utf8"));
        if (cwd !== undefined) return cwd;
        start = end + 1;
      }
      // An unfinished last line may be a write still landing: it only counts once its newline arrives.
      carry = data.subarray(start);
    }
    return undefined;
  } finally {
    closeSync(fd);
  }
}

function byteAt(path: string, position: number): number | undefined {
  const fd = openSync(path, "r");
  try {
    const one = Buffer.alloc(1);
    return readSync(fd, one, 0, 1, position) === 1 ? one[0] : undefined;
  } finally {
    closeSync(fd);
  }
}

/**
 * Claude Code's own transcripts for one session: `<config>/projects/<dir>/<sid>.jsonl` plus the `<sid>/`
 * directory (subagent transcripts, workflow journals). They live outside the work dirs, so PathGuard can't
 * vouch for their paths; the control plane names a cwd (inside the work dirs) and a session id (a UUID),
 * and the node builds every path itself.
 *
 * A session is served only if its own transcript records a cwd inside the work dirs. The dir name can't be
 * trusted for that: the encoding is lossy (/a/b-c, /a/b/c and /a/b.c share one name), so a whitelisted path
 * can collide with a session that ran outside the whitelist. From the project dir down (the project dir
 * included) no symlink is followed; `<config>/projects` itself is the node owner's own configuration.
 */
export class TranscriptOps {
  private readonly guard: PathGuard;
  private readonly configDir: () => string;

  constructor(guard: PathGuard, configDir: () => string = () => defaultClaudeConfigDir()) {
    this.guard = guard;
    this.configDir = configDir;
  }

  private ranInsideWorkDirs(main: string): boolean {
    const cwd = recordedCwd(main);
    if (cwd === undefined) return false;
    try {
      this.guard.resolveInside(cwd);
      return true;
    } catch (error) {
      if (error instanceof RpcError) return false;
      throw error;
    }
  }

  private servable(dir: string, sessionId: string): boolean {
    const main = join(dir, sessionId + MAIN_SUFFIX);
    return isRealDirectory(dir) && isRegularFile(main) && this.ranInsideWorkDirs(main);
  }

  /** The session's project dir, or undefined when this node has no servable transcript for it. */
  private projectDir(cwd: string, sessionId: string): string | undefined {
    const real = this.guard.resolveInside(cwd);
    const root = join(this.configDir(), PROJECTS_DIRNAME);
    const named = [...new Set([real, cwd].map((dir) => join(root, dir.replace(NON_ALNUM, "-"))))];
    const preferred = named.find((dir) => this.servable(dir, sessionId));
    if (preferred !== undefined) return preferred;
    // A Claude Code release that renames project dirs must not lose transcripts: look the session up by id,
    // under the same proof of where it ran.
    let names: string[];
    try {
      names = readdirSync(root);
    } catch (error) {
      if (ABSENT.has((error as NodeJS.ErrnoException).code ?? "")) return undefined;
      throw error;
    }
    return names
      .map((name) => join(root, name))
      .filter((dir) => !named.includes(dir) && isRegularFile(join(dir, sessionId + MAIN_SUFFIX)))
      .find((dir) => this.servable(dir, sessionId));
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
    add(join(dir, params.session_id + MAIN_SUFFIX), params.session_id + MAIN_SUFFIX);
    const walk = (abs: string, rel: string, depth: number): void => {
      if (depth > MAX_WALK_DEPTH) return;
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
        if (entry.isDirectory()) walk(childAbs, childRel, depth + 1);
        else if (entry.isFile() && ARTIFACT_SUFFIXES.some((suffix) => entry.name.endsWith(suffix))) add(childAbs, childRel);
      }
    };
    const sessionDir = join(dir, params.session_id);
    if (isRealDirectory(sessionDir)) walk(sessionDir, params.session_id, 1);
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
      const size = statSync(path).size;
      if (size !== params.expected_size) throw changed(size, params.expected_size);
      if (params.length > size) throw invalid(`length ${params.length} is beyond the end (${size})`);
      if (params.length > 0 && byteAt(path, params.length - 1) !== NEWLINE) {
        throw invalid(`cut at ${params.length} is not on a line boundary`);
      }
      this.backup(dir, params.session_id, path);
      // Measure again after the copy: a write landing meanwhile would otherwise be cut away unseen.
      const settled = statSync(path).size;
      if (settled !== params.expected_size) throw changed(settled, params.expected_size);
      if (params.length === 0) writeFileSync(path, EMPTY_TRANSCRIPT);
      else truncateSync(path, params.length);
      return { ok: true };
    });
  }

  /** `<sid>.rewind-<epoch ms>.bak`, never overwriting one, newest 3 kept (older second-stamped ones sort first). */
  private backup(dir: string, sessionId: string, path: string): void {
    const prefix = sessionId + BACKUP_PREFIX;
    for (let stamp = Date.now(); ; stamp += 1) {
      try {
        copyFileSync(path, join(dir, `${prefix}${stamp}${BACKUP_SUFFIX}`), fsConstants.COPYFILE_EXCL);
        break;
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
      }
    }
    const stampOf = (name: string): number => Number(name.slice(prefix.length, -BACKUP_SUFFIX.length));
    const backups = readdirSync(dir)
      .filter((name) => name.startsWith(prefix) && name.endsWith(BACKUP_SUFFIX) && Number.isFinite(stampOf(name)))
      .sort((a, b) => stampOf(a) - stampOf(b));
    for (const name of backups.slice(0, Math.max(0, backups.length - BACKUPS_KEPT))) {
      rmSync(join(dir, name), { force: true });
    }
  }
}
