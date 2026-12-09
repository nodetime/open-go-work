import { integer, primaryKey, sqliteTable, text } from "drizzle-orm/sqlite-core";

// Single source of truth for the node DB structure: `npm run db:generate` diffs this file
// against drizzle/ and emits the next migration, which must then be registered in
// migration-manifest.ts (additive vs destructive decides the write floor).

export const kv = sqliteTable("kv", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
  updatedAt: text("updated_at").notNull(),
});

export const commandReceipt = sqliteTable("command_receipt", {
  requestId: text("request_id").primaryKey(),
  method: text("method").notNull(),
  resultJson: text("result_json").notNull(),
  createdAt: text("created_at").notNull(),
});

export const auditLog = sqliteTable("audit_log", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  at: text("at").notNull(),
  action: text("action").notNull(),
  detailJson: text("detail_json").notNull(),
  reported: integer("reported").notNull().default(0),
});

export const assessment = sqliteTable("assessment", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  checkedAt: text("checked_at").notNull(),
  verdict: text("verdict").notNull(),
  itemsJson: text("items_json").notNull(),
});

export const streamIndex = sqliteTable(
  "stream_index",
  {
    channel: text("channel").notNull(),
    seq: integer("seq").notNull(),
    segment: text("segment").notNull(),
    offset: integer("offset").notNull(),
    length: integer("length").notNull(),
    ts: integer("ts").notNull(),
    kind: text("kind"),
  },
  (table) => [primaryKey({ columns: [table.channel, table.seq] })],
);

export const streamCursor = sqliteTable("stream_cursor", {
  channel: text("channel").primaryKey(),
  ackedSeq: integer("acked_seq").notNull().default(0),
  state: text("state").notNull(),
  endedAt: text("ended_at"),
  updatedAt: text("updated_at").notNull(),
});

export const deployment = sqliteTable("deployment", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  project: text("project").notNull(),
  revision: text("revision").notNull(),
  imageRef: text("image_ref").notNull(),
  composeHash: text("compose_hash").notNull(),
  state: text("state").notNull(),
  startedAt: text("started_at").notNull(),
  finishedAt: text("finished_at"),
  resultJson: text("result_json"),
});

export const upgradeHistory = sqliteTable("upgrade_history", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  fromVersion: text("from_version").notNull(),
  toVersion: text("to_version").notNull(),
  state: text("state").notNull(),
  reason: text("reason"),
  at: text("at").notNull(),
});

/** Migrator bookkeeping beside drizzle's __drizzle_migrations: write_floor (lowest program schema version allowed to write). */
export const schemaMeta = sqliteTable("schema_meta", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
});
