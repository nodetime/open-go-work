import { createHash } from "node:crypto";
import { lstatSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

const PERMISSION_MASK = 0o777;
const FIELD_SEPARATOR = Buffer.from([0]);

export interface PackFile {
  path: string;
  mode: number;
  data: Buffer;
}

/**
 * Same byte layout as the control plane (modules/open_workd/domain/packs.py): files sorted by the UTF-8 bytes
 * of the relative path, each fed as `path \0 mode \0 size \0 content` with mode in decimal.
 */
export function packDigest(files: readonly PackFile[]): string {
  const hash = createHash("sha256");
  const sorted = files.map((file) => ({ file, key: Buffer.from(file.path) })).sort((a, b) => Buffer.compare(a.key, b.key));
  for (const { file, key } of sorted) {
    hash.update(key);
    hash.update(FIELD_SEPARATOR);
    hash.update(String(file.mode));
    hash.update(FIELD_SEPARATOR);
    hash.update(String(file.data.length));
    hash.update(FIELD_SEPARATOR);
    hash.update(file.data);
  }
  return hash.digest("hex");
}

/** Reads regular files under a pack directory; symlinks and special files are not pack content. */
export function readPackDir(root: string, relative = ""): PackFile[] {
  const files: PackFile[] = [];
  for (const entry of readdirSync(join(root, relative)).sort()) {
    const rel = relative === "" ? entry : `${relative}/${entry}`;
    const info = lstatSync(join(root, rel));
    if (info.isDirectory()) files.push(...readPackDir(root, rel));
    else if (info.isFile()) files.push({ path: rel, mode: info.mode & PERMISSION_MASK, data: readFileSync(join(root, rel)) });
  }
  return files;
}
