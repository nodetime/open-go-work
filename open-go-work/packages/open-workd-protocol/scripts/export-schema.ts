import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { SCHEMA_REGISTRY } from "../src/index.ts";

export const SCHEMA_FILE_URL = new URL("../schema/open-workd-protocol.schema.json", import.meta.url);
const JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema";
const JSON_INDENT = 2;

/** 递归按键名排序,保证输出与 zod 内部插入顺序无关。数组保持原顺序(语义相关)。 */
function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortKeys);
  if (value === null || typeof value !== "object") return value;
  const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return Object.fromEntries(entries.map(([key, child]) => [key, sortKeys(child)]));
}

export function renderSchemaFile(): string {
  const registry = z.registry<{ id: string }>();
  for (const [name, schema] of Object.entries(SCHEMA_REGISTRY)) {
    registry.add(schema, { id: name });
  }
  // 嵌套的具名 schema(如 Assessment)输出为 $ref,让 Python 侧生成单一模型而非重复内联。
  const { schemas } = z.toJSONSchema(registry, {
    target: "draft-2020-12",
    uri: (id) => `#/$defs/${id}`,
  });
  const defs: Record<string, unknown> = {};
  for (const [name, schema] of Object.entries(schemas)) {
    const { $schema: _draft, $id: _id, id: _legacyId, ...body } = schema as Record<string, unknown>;
    defs[name] = body;
  }
  const doc = { $schema: JSON_SCHEMA_DRAFT, title: "open-workd-protocol", $defs: defs };
  return `${JSON.stringify(sortKeys(doc), null, JSON_INDENT)}\n`;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  mkdirSync(new URL("./", SCHEMA_FILE_URL), { recursive: true });
  writeFileSync(SCHEMA_FILE_URL, renderSchemaFile());
}
