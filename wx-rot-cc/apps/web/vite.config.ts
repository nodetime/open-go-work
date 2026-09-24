import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// 构建时刻注入前端,页面角落可见——「改了没生效」一眼分辨是不是旧缓存
const buildTime = new Date().toLocaleString("zh-CN", {
  hour12: false,
  timeZone: "Asia/Shanghai",
})

// base './':构建产物可部署在任意子路径(nginx 挂 /wxrot/ 等场景)
export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  define: {
    __BUILD_TIME__: JSON.stringify(buildTime),
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8300",
    },
  },
})
