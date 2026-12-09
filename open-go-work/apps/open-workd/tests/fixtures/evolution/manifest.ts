import { fileURLToPath } from "node:url";
import type { MigrationManifestEntry } from "../../../src/store/migrate.ts";

export const EVOLUTION_DIR = fileURLToPath(new URL(".", import.meta.url));
export const EVOLUTION_MIGRATIONS_DIR = fileURLToPath(new URL("./drizzle/", import.meta.url));

// Version 1 baseline, version 2 additive (nullable column), version 3 destructive (drop a column
// and tighten another, which drizzle-kit emits as a __new_ table rebuild).
export const EVOLUTION_MANIFEST: readonly MigrationManifestEntry[] = [
  { tag: "20261209175720_baseline", destructive: false, writeFloor: 0 },
  { tag: "20261209175722_add_nickname", destructive: false, writeFloor: 0 },
  { tag: "20261209175731_drop_legacy", destructive: true, writeFloor: 3 },
];
