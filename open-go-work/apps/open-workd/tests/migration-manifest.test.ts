import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { APP_MIGRATIONS_DIR, loadMigrations, type Migration, type MigrationManifestEntry } from "../src/store/migrate.ts";
import { MIGRATION_MANIFEST } from "../src/store/migration-manifest.ts";
import { EVOLUTION_DIR, EVOLUTION_MANIFEST, EVOLUTION_MIGRATIONS_DIR } from "./fixtures/evolution/manifest.ts";

const PACKAGE_DIR = fileURLToPath(new URL("..", import.meta.url));
const DRIZZLE_KIT = fileURLToPath(new URL("../node_modules/.bin/drizzle-kit", import.meta.url));
// drizzle-kit's SQLite table rebuild creates "__new_<table>"; any of these means old code may break.
const DESTRUCTIVE_SQL = [/\bDROP\s+TABLE\b/i, /\bDROP\s+COLUMN\b/i, /\bRENAME\b/i, /__new_/];
const TIMESTAMP_PREFIX = /^(\d{14})_/;

const MIGRATION_SETS: [string, string, readonly MigrationManifestEntry[]][] = [
  ["app", APP_MIGRATIONS_DIR, MIGRATION_MANIFEST],
  ["fixture", EVOLUTION_MIGRATIONS_DIR, EVOLUTION_MANIFEST],
];

function looksDestructive(migration: Migration): boolean {
  return migration.statements.some((statement) => DESTRUCTIVE_SQL.some((pattern) => pattern.test(statement)));
}

for (const [label, dir, manifest] of MIGRATION_SETS) {
  test(`should register every generated migration in order when loading the ${label} set`, () => {
    const tags = readdirSync(dir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
    assert.deepEqual(manifest.map((entry) => entry.tag), tags);
    assert.equal(loadMigrations(dir, manifest).length, tags.length);
  });

  test(`should mark a migration destructive when its SQL drops renames or rebuilds in the ${label} set`, () => {
    for (const migration of loadMigrations(dir, manifest)) {
      if (looksDestructive(migration)) assert.equal(migration.destructive, true, migration.tag);
    }
  });

  test(`should raise the write floor only on destructive migrations in the ${label} set`, () => {
    let floor = 0;
    for (const migration of loadMigrations(dir, manifest)) {
      if (migration.destructive) floor = migration.version;
      assert.equal(migration.writeFloor, floor, migration.tag);
    }
  });

  test(`should use distinct timestamp prefixes when ordering the ${label} set`, () => {
    // drizzle-kit orders by folder name; two migrations generated in the same second would sort by name.
    const prefixes = manifest.map((entry) => TIMESTAMP_PREFIX.exec(entry.tag)?.[1]);
    assert.ok(prefixes.every((prefix) => prefix !== undefined));
    assert.equal(new Set(prefixes).size, prefixes.length);
  });
}

for (const [label, cwd] of [["app", PACKAGE_DIR], ["fixture", EVOLUTION_DIR]] as const) {
  test(`should report no schema drift when drizzle-kit regenerates the ${label} set`, () => {
    const output = execFileSync(DRIZZLE_KIT, ["generate", "--explain", "--output", "json"], { cwd, encoding: "utf8" });
    assert.deepEqual(JSON.parse(output.trim().split("\n").at(-1) ?? ""), { status: "no_changes", dialect: "sqlite" });
  });
}
