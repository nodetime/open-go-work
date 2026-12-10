import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

// DOM 测试专用配置:注意 vitest.config.ts 存在时完全替代 vite.config.ts,
// alias 必须重抄;只收 tests/dom/**,tests/ 下的 node --test 纯逻辑测试不动。
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  test: {
    environment: "jsdom",
    include: ["tests/dom/**/*.test.{ts,tsx}"],
    setupFiles: ["tests/dom/setup.ts"],
  },
})
