import { StrictMode } from 'react'
import * as React from 'react'
import * as ReactDOM from 'react-dom/client'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { MotionConfig } from 'motion/react'
import './index.css'
import App from './App.tsx'
import { RootErrorBoundary } from './components/RootErrorBoundary'
import { installChunkRecovery } from './lib/lazy'

// a11y 树审计(仅开发期):控制台直报可访问性违规——a11y 树是 agent 读
// 页面的 API,这里就是它的质量线。生产构建经 import.meta.env.DEV 死代码
// 消除,axe 不进产物;启动失败只降级告警,绝不拦入口。
if (import.meta.env.DEV) {
  import('@axe-core/react')
    .then(({ default: axe }) => axe(React, ReactDOM, 1000))
    .catch((e) => console.warn('[axe] dev 审计未启用:', e))
}

// 分包加载失败自愈:发版后旧页面懒加载旧分包 404 → 刷新一次去拿新清单(见 lib/lazy.ts)
installChunkRecovery()

// URL 路由化:视图/会话直达靠路径,深链由服务端 SPA fallback 兜底
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* reducedMotion=user:motion 全局尊重系统「减弱动态效果」设置 */}
    <MotionConfig reducedMotion="user">
      <BrowserRouter>
        {/* 根错误边界:任何渲染/加载错误都给一张能读懂的卡,而不是白屏 */}
        <RootErrorBoundary>
          <App />
        </RootErrorBoundary>
      </BrowserRouter>
    </MotionConfig>
  </StrictMode>,
)
