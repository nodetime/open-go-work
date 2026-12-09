import { defineConfig } from "drizzle-kit";

// Test-only migration set: simulates an additive then a destructive release on top of a baseline.
export default defineConfig({
  dialect: "sqlite",
  schema: "./schema.ts",
  out: "./drizzle",
});
