import { lstatSync, realpathSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { ERROR_CODES } from "@ogw/open-workd-protocol";
import { RpcError } from "../link/rpc-error.ts";

function contains(root: string, target: string): boolean {
  const rel = relative(root, target);
  return rel === "" || (rel !== ".." && !rel.startsWith(`..${sep}`) && !isAbsolute(rel));
}

function isSymlink(path: string): boolean {
  try {
    return lstatSync(path).isSymbolicLink();
  } catch {
    return false;
  }
}

function outOfBounds(path: string): RpcError {
  return new RpcError(ERROR_CODES.pathOutOfBounds, `path is outside the node work dirs: ${path}`);
}

/**
 * Confines every path the control plane names to the node's work_dirs whitelist. Paths are compared after
 * realpath, so a symlink inside a work dir that points out of it is rejected rather than followed. The
 * check is by path at call time: it cannot stop a process that swaps a component between check and use,
 * which is accepted because work dirs are the user's own directories.
 */
export class PathGuard {
  private readonly workDirs: () => string[];

  constructor(workDirs: () => string[]) {
    this.workDirs = workDirs;
  }

  private realRoots(): string[] {
    const roots: string[] = [];
    for (const dir of this.workDirs()) {
      try {
        roots.push(realpathSync(dir));
      } catch {
        // A configured dir that no longer exists simply grants nothing.
      }
    }
    return roots;
  }

  /**
   * Real, absolute location of `path` (following symlinks), or of where it would be created: the nearest
   * existing ancestor is resolved and the not-yet-existing remainder appended. Throws -32002 when outside.
   */
  resolveInside(path: string): string {
    if (!isAbsolute(path) || path.includes("\0")) throw outOfBounds(path);
    const absolute = resolve(path);
    const remainder: string[] = [];
    let probe = absolute;
    let real: string | undefined;
    while (real === undefined) {
      try {
        real = realpathSync(probe);
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        // ENOTDIR/ELOOP are not "missing": treat as unusable instead of walking past them.
        if (code !== "ENOENT") throw outOfBounds(path);
        // realpath also fails ENOENT on a dangling symlink, whose target would be created on write: never a
        // "not yet existing" name. Rejecting it covers every component, since the walk visits each one.
        if (isSymlink(probe)) throw outOfBounds(path);
        const parent = dirname(probe);
        if (parent === probe) throw outOfBounds(path);
        remainder.unshift(basename(probe));
        probe = parent;
      }
    }
    const target = join(real, ...remainder);
    if (!this.realRoots().some((root) => contains(root, target))) throw outOfBounds(path);
    return target;
  }

  /**
   * Like resolveInside, but a symlink at the final component is itself the entry (not its target), so
   * stat/remove/rename act on the link. Its parent is still resolved and confined.
   */
  resolveEntry(path: string): string {
    if (!isAbsolute(path) || path.includes("\0")) throw outOfBounds(path);
    const absolute = resolve(path);
    if (!isSymlink(absolute)) return this.resolveInside(absolute);
    return join(this.resolveInside(dirname(absolute)), basename(absolute));
  }

  /** True when `real` is exactly a whitelisted root; those are never removed or renamed. */
  isRoot(real: string): boolean {
    return this.realRoots().includes(real);
  }
}
