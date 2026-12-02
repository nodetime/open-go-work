import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// 构建时刻注入前端,页面角落可见——「改了没生效」一眼分辨是不是旧缓存
const buildTime = new Date().toLocaleString("zh-CN", {
  hour12: false,
  timeZone: "Asia/Shanghai",
})

// base '/':BrowserRouter 绝对路径路由,深链(/chat/2/s/17)刷新时相对
// 解析 './assets' 会指向 /chat/2/s/assets 而 404——资产必须根绝对引用
export default defineConfig({
  base: "/",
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
      // P2 WS 推送:dev 预览(5199)也要透传 /ws/events(连接失败只会
      // 退回 5s 轮询,但预览就该看到真链路)
      "/ws": { target: "ws://127.0.0.1:8300", ws: true },
    },
  },
})
