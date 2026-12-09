import type { MigrationManifestEntry } from "./migrate.ts";

/**
 * One entry per folder under drizzle/, in folder order (append only; never edit a shipped entry).
 * - Additive (create table, add nullable/defaulted column, create index): destructive false, writeFloor unchanged.
 * - Subtractive (drop column/table, rename, retype, tighten a constraint): destructive true, writeFloor = this
 *   migration's version (1-based position), so older programs refuse to write the contracted schema.
 * Subtractive changes ship as expand/contract over two releases; see design doc section 5.6.
 */
export const MIGRATION_MANIFEST: readonly MigrationManifestEntry[] = [
  { tag: "20261209175544_baseline", destructive: false, writeFloor: 0 },
];
