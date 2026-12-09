import type { DatabaseSync } from "node:sqlite";
import { drizzle, type NodeSQLiteDatabase } from "drizzle-orm/node-sqlite";

export type Orm = NodeSQLiteDatabase;

// Callers keep passing the raw DatabaseSync (pragmas, transactions, tests); the Drizzle wrapper is
// derived once per connection so prepared statements and the dialect are not rebuilt per call.
const wrappers = new WeakMap<DatabaseSync, Orm>();

export function orm(db: DatabaseSync): Orm {
  let wrapper = wrappers.get(db);
  if (!wrapper) {
    wrapper = drizzle({ client: db });
    wrappers.set(db, wrapper);
  }
  return wrapper;
}
