import { integer, sqliteTable, text } from "drizzle-orm/sqlite-core";

export const schemaMeta = sqliteTable("schema_meta", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
});

export const parent = sqliteTable("parent", {
  id: integer("id").primaryKey(),
  name: text("name").notNull(),
  nickname: text("nickname").notNull().default(""),
});

export const child = sqliteTable("child", {
  id: integer("id").primaryKey(),
  parentId: integer("parent_id")
    .notNull()
    .references(() => parent.id),
  note: text("note").notNull(),
});
