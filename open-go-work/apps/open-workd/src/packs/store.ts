import { chmodSync, existsSync, mkdirSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { PACK_MAX_BYTES, type PacksPutParamsSchema } from "@ogw/open-workd-protocol";
import type { z } from "zod";
import type { NodeLayout } from "../paths.ts";
import { packDigest, readPackDir, type PackFile } from "./digest.ts";

export type PacksPutParams = z.infer<typeof PacksPutParamsSchema>;

const PACK_NAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const TMP_SUFFIX = ".tmp";
const OLD_SUFFIX = ".old";
const OWNER_READ_WRITE = 0o600;
const PERMISSION_MASK = 0o777;
const BASE64_BYTES_PER_CHAR = 3 / 4;

/** Raised for content the node refuses; the RPC layer maps it to invalid params. */
export class PackRejectedError extends Error {}

function assertName(name: string): void {
  if (!PACK_NAME_PATTERN.test(name)) throw new PackRejectedError(`invalid pack name: ${name}`);
}

function assertRelativePath(path: string): void {
  const parts = path.split("/");
  const bad = path.includes("\\") || path.includes("\0") || parts.some((part) => part === "" || part === "." || part === "..");
  if (bad) throw new PackRejectedError(`invalid pack file path: ${path}`);
}

/** Local directory of a synced pack (it may not exist yet); the node-exec task passes it to --plugin-dir. */
export function packDir(layout: NodeLayout, name: string): string {
  assertName(name);
  return join(layout.packsDir, name);
}

// A crash between the two renames of a swap leaves only `<name>.old`; put the previous version back.
function recoverInterruptedSwap(layout: NodeLayout): void {
  if (!existsSync(layout.packsDir)) return;
  for (const entry of readdirSync(layout.packsDir)) {
    if (!entry.endsWith(OLD_SUFFIX)) continue;
    const name = entry.slice(0, -OLD_SUFFIX.length);
    if (existsSync(join(layout.packsDir, name))) rmSync(join(layout.packsDir, entry), { recursive: true, force: true });
    else renameSync(join(layout.packsDir, entry), join(layout.packsDir, name));
  }
}

export function packsManifest(layout: NodeLayout): { name: string; sha256: string }[] {
  recoverInterruptedSwap(layout);
  if (!existsSync(layout.packsDir)) return [];
  return readdirSync(layout.packsDir)
    .filter((entry) => !entry.endsWith(TMP_SUFFIX) && PACK_NAME_PATTERN.test(entry))
    .sort()
    .map((name) => ({ name, sha256: packDigest(readPackDir(join(layout.packsDir, name))) }));
}

function decodeFiles(params: PacksPutParams): PackFile[] {
  // Estimate from the encoded length first so an oversized request is refused before allocating the buffers.
  const estimated = params.files.reduce((sum, file) => sum + file.data_base64.length * BASE64_BYTES_PER_CHAR, 0);
  if (estimated > PACK_MAX_BYTES) throw new PackRejectedError(`pack ${params.name} exceeds ${PACK_MAX_BYTES} bytes`);
  const seen = new Set<string>();
  let total = 0;
  const files = params.files.map((file) => {
    assertRelativePath(file.path);
    if (seen.has(file.path)) throw new PackRejectedError(`duplicate pack file path: ${file.path}`);
    seen.add(file.path);
    // The manifest re-reads files as the owner, so a mode without owner read/write could never be verified.
    if (file.mode > PERMISSION_MASK || (file.mode & OWNER_READ_WRITE) !== OWNER_READ_WRITE) {
      throw new PackRejectedError(`unsupported file mode for ${file.path}`);
    }
    const data = Buffer.from(file.data_base64, "base64");
    total += data.length;
    return { path: file.path, mode: file.mode, data };
  });
  if (total > PACK_MAX_BYTES) throw new PackRejectedError(`pack ${params.name} exceeds ${PACK_MAX_BYTES} bytes`);
  return files;
}

/** Verifies, writes to `<name>.tmp`, then swaps it in; readers never see a half-written pack. */
export function installPack(layout: NodeLayout, params: PacksPutParams): void {
  assertName(params.name);
  const files = decodeFiles(params);
  if (packDigest(files) !== params.sha256) throw new PackRejectedError(`pack ${params.name} content does not match its sha256`);
  recoverInterruptedSwap(layout);
  const finalDir = join(layout.packsDir, params.name);
  const tmpDir = `${finalDir}${TMP_SUFFIX}`;
  const oldDir = `${finalDir}${OLD_SUFFIX}`;
  mkdirSync(layout.packsDir, { recursive: true });
  rmSync(tmpDir, { recursive: true, force: true });
  mkdirSync(tmpDir, { recursive: true });
  for (const file of files) {
    const target = join(tmpDir, file.path);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, file.data);
    // writeFileSync's mode is masked by umask; chmod makes it exact.
    chmodSync(target, file.mode);
  }
  if (existsSync(finalDir)) {
    rmSync(oldDir, { recursive: true, force: true });
    renameSync(finalDir, oldDir);
  }
  renameSync(tmpDir, finalDir);
  rmSync(oldDir, { recursive: true, force: true });
}
