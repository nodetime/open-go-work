import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { SCHEMA_REGISTRY } from "../src/index.ts";
import { renderSchemaFile, SCHEMA_FILE_URL } from "../scripts/export-schema.ts";

interface SchemaDoc {
  $defs: Record<string, { additionalProperties?: unknown }>;
}

test("should match the committed file byte for byte when the schema is re-exported", () => {
  assert.equal(renderSchemaFile(), readFileSync(SCHEMA_FILE_URL, "utf8"));
});

test("should produce identical output when the exporter runs twice", () => {
  assert.equal(renderSchemaFile(), renderSchemaFile());
});

test("should contain every registered name in $defs when exported", () => {
  const doc = JSON.parse(renderSchemaFile()) as SchemaDoc;
  assert.deepEqual(Object.keys(doc.$defs), Object.keys(SCHEMA_REGISTRY).sort());
});

test("should forbid unknown keys when an object schema is exported", () => {
  const doc = JSON.parse(renderSchemaFile()) as SchemaDoc;
  assert.equal(doc.$defs["Auth"]?.additionalProperties, false);
});
