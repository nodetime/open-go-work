import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { authPayload, METHODS, PROTOCOL_VERSION, SCHEMA_REGISTRY } from "../src/index.ts";

const FIXTURE_ROOT = new URL("../fixtures/", import.meta.url);
const MIN_INVALID_FIXTURES = 24;

interface Fixture {
  file: string;
  schemaName: string;
  data: unknown;
}

function loadFixtures(kind: "valid" | "invalid"): Fixture[] {
  const dir = new URL(`${kind}/`, FIXTURE_ROOT);
  return readdirSync(dir)
    .filter((file) => file.endsWith(".json"))
    .map((file) => ({
      file,
      schemaName: file.split(".")[0] ?? "",
      data: JSON.parse(readFileSync(new URL(file, dir), "utf8")) as unknown,
    }));
}

test("should accept every valid fixture when parsed with its named schema", () => {
  const fixtures = loadFixtures("valid");
  assert.ok(fixtures.length > 0);
  for (const { file, schemaName, data } of fixtures) {
    const schema = SCHEMA_REGISTRY[schemaName];
    assert.ok(schema, `unknown schema name in ${file}`);
    const result = schema.safeParse(data);
    assert.ok(result.success, `${file} should be valid: ${JSON.stringify(result.error?.issues)}`);
  }
});

test("should reject every invalid fixture when parsed with its named schema", () => {
  const fixtures = loadFixtures("invalid");
  assert.ok(fixtures.length >= MIN_INVALID_FIXTURES);
  for (const { file, schemaName, data } of fixtures) {
    const schema = SCHEMA_REGISTRY[schemaName];
    assert.ok(schema, `unknown schema name in ${file}`);
    assert.equal(schema.safeParse(data).success, false, `${file} should be rejected`);
  }
});

test("should have at least one valid fixture when a schema is registered", () => {
  const covered = new Set(loadFixtures("valid").map((f) => f.schemaName));
  const missing = Object.keys(SCHEMA_REGISTRY).filter((name) => !covered.has(name));
  assert.deepEqual(missing, []);
});

test("should register params and result schemas when a method is declared", () => {
  for (const [method, meta] of Object.entries(METHODS)) {
    const base = method.replace(/(^|[._])([a-z])/g, (_m, _s, ch: string) => ch.toUpperCase());
    assert.ok(SCHEMA_REGISTRY[`${base}Params`], `${base}Params`);
    if (meta.kind === "request") {
      assert.ok(SCHEMA_REGISTRY[`${base}Result`], `${base}Result`);
    }
  }
});

test("should join nonce, node id and timestamp with dots when building the auth payload", () => {
  assert.equal(authPayload("abc", 7, 1700000000000), "abc.7.1700000000000");
});

test("should expose protocol version 2 when constants are imported", () => {
  assert.equal(PROTOCOL_VERSION, 2);
});
