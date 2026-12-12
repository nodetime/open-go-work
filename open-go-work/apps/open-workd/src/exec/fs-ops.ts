import { closeSync, constants, lstatSync, mkdirSync, openSync, readdirSync, readSync, renameSync, rmSync, statSync, writeFileSync, type Stats } from "node:fs";
import { basename, join } from "node:path";
import type { z } from "zod";
import {
  ERROR_CODES,
  FS_LIST_DEPTH_MIN,
  FS_READ_MAX_BYTES,
  type FsEntrySchema,
  type FsListParamsSchema,
  type FsMkdirParamsSchema,
  type FsReadParamsSchema,
  type FsRemoveParamsSchema,
  type FsRenameParamsSchema,
  type FsStatParamsSchema,
  type FsWriteParamsSchema,
} from "@ogw/open-workd-protocol";
import { JSONRPC_INVALID_PARAMS, RpcError } from "../link/rpc-error.ts";
import type { PathGuard } from "./path-guard.ts";

type FsEntry = z.infer<typeof FsEntrySchema>;
type ListParams = z.infer<typeof FsListParamsSchema>;
type StatParams = z.infer<typeof FsStatParamsSchema>;
type ReadParams = z.infer<typeof FsReadParamsSchema>;
type WriteParams = z.infer<typeof FsWriteParamsSchema>;
type MkdirParams = z.infer<typeof FsMkdirParamsSchema>;
type RemoveParams = z.infer<typeof FsRemoveParamsSchema>;
type RenameParams = z.infer<typeof FsRenameParamsSchema>;

const WRITE_MODE_CREATE = "create";
const WRITE_FILE_MODE = 0o666;
const NO_FOLLOW = constants.O_NOFOLLOW ?? 0;
const CREATE_FLAGS = constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | NO_FOLLOW;
const OVERWRITE_FLAGS = constants.O_WRONLY | constants.O_CREAT | constants.O_TRUNC | NO_FOLLOW;

/** Filesystem errors the caller can act on become invalid-params; anything else stays an internal error. */
function mapFsError(error: unknown, path: string): never {
  const code = (error as NodeJS.ErrnoException).code;
  const reason: Record<string, string> = {
    ENOENT: "no such file or directory",
    EEXIST: "already exists",
    ENOTDIR: "not a directory",
    EISDIR: "is a directory",
    ERR_FS_EISDIR: "is a directory (use recursive)",
    ENOTEMPTY: "directory not empty",
    EACCES: "permission denied",
    EPERM: "operation not permitted",
  };
  if (code !== undefined && code in reason) throw new RpcError(JSONRPC_INVALID_PARAMS, `${reason[code]}: ${path}`);
  throw error;
}

export function guarded<T>(path: string, action: () => T): T {
  try {
    return action();
  } catch (error) {
    if (error instanceof RpcError) throw error;
    return mapFsError(error, path);
  }
}

function kindOf(stats: Stats): FsEntry["kind"] {
  if (stats.isSymbolicLink()) return "symlink";
  return stats.isDirectory() ? "dir" : "file";
}

function entryOf(path: string, stats: Stats): FsEntry {
  return { name: basename(path), path, kind: kindOf(stats), size: stats.size, mtime_ms: Math.floor(stats.mtimeMs) };
}

function listInto(dir: string, depth: number, out: FsEntry[]): void {
  for (const name of readdirSync(dir).sort()) {
    const path = join(dir, name);
    const stats = lstatSync(path);
    out.push(entryOf(path, stats));
    // Symlinked directories are listed as links and never descended: their target may be outside the whitelist.
    if (depth > FS_LIST_DEPTH_MIN && stats.isDirectory()) listInto(path, depth - 1, out);
  }
}

export class FsOps {
  private readonly guard: PathGuard;

  constructor(guard: PathGuard) {
    this.guard = guard;
  }

  list(params: ListParams): { entries: FsEntry[] } {
    const dir = this.guard.resolveInside(params.path);
    return guarded(params.path, () => {
      const entries: FsEntry[] = [];
      listInto(dir, params.depth ?? FS_LIST_DEPTH_MIN, entries);
      return { entries };
    });
  }

  stat(params: StatParams): FsEntry {
    const path = this.guard.resolveEntry(params.path);
    return guarded(params.path, () => entryOf(path, lstatSync(path)));
  }

  read(params: ReadParams): { data_base64: string; total_size: number } {
    const path = this.guard.resolveInside(params.path);
    return guarded(params.path, () => {
      const total = statSync(path);
      if (!total.isFile()) throw new RpcError(JSONRPC_INVALID_PARAMS, `not a regular file: ${params.path}`);
      const offset = params.offset ?? 0;
      // The schema caps length, but a missing length means "as much as one reply may carry", never the whole file.
      const length = Math.min(params.length ?? FS_READ_MAX_BYTES, FS_READ_MAX_BYTES, Math.max(0, total.size - offset));
      const buffer = Buffer.alloc(length);
      const fd = openSync(path, "r");
      try {
        const read = readSync(fd, buffer, 0, length, offset);
        return { data_base64: buffer.subarray(0, read).toString("base64"), total_size: total.size };
      } finally {
        closeSync(fd);
      }
    });
  }

  write(params: WriteParams): { ok: true } {
    const path = this.guard.resolveInside(params.path);
    // O_NOFOLLOW: the path is already resolved, so a symlink at the final component can only have been swapped
    // in after the check; refusing to follow it closes that window.
    const flags = params.mode === WRITE_MODE_CREATE ? CREATE_FLAGS : OVERWRITE_FLAGS;
    guarded(params.path, () => {
      const fd = openSync(path, flags, WRITE_FILE_MODE);
      try {
        writeFileSync(fd, Buffer.from(params.data_base64, "base64"));
      } finally {
        closeSync(fd);
      }
    });
    return { ok: true };
  }

  mkdir(params: MkdirParams): { ok: true } {
    const path = this.guard.resolveInside(params.path);
    guarded(params.path, () => mkdirSync(path, { recursive: true }));
    return { ok: true };
  }

  remove(params: RemoveParams): { ok: true } {
    const path = this.guard.resolveEntry(params.path);
    if (this.guard.isRoot(path)) throw new RpcError(ERROR_CODES.pathOutOfBounds, `refusing to remove a work dir root: ${params.path}`);
    guarded(params.path, () => rmSync(path, { recursive: params.recursive, force: false }));
    return { ok: true };
  }

  rename(params: RenameParams): { ok: true } {
    const from = this.guard.resolveEntry(params.from);
    const to = this.guard.resolveEntry(params.to);
    if (this.guard.isRoot(to)) throw new RpcError(ERROR_CODES.pathOutOfBounds, `refusing to replace a work dir root: ${params.to}`);
    if (this.guard.isRoot(from)) throw new RpcError(ERROR_CODES.pathOutOfBounds, `refusing to rename a work dir root: ${params.from}`);
    guarded(params.from, () => renameSync(from, to));
    return { ok: true };
  }
}
