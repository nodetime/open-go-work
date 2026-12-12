/** 懒加载分包的加载与自愈。
 *
 * 发版后,发版前打开的页面还记着旧哈希的分包名:懒加载一到就是 404,抛出来没人接,
 * React 会把整个应用卸掉——整页白屏、什么都点不了(2026-12-12 实报:一点「打开终端」就白屏)。
 * 对策:分包加载失败就整页刷新一次去拿新清单;同一份构建里已经刷过还失败就不再刷
 * (防死循环),交给根错误边界把话说清楚。 */
import { lazy, type ComponentType } from "react"

declare const __BUILD_TIME__: string

/** 同一份构建里只自动刷新一次:构建标识变了(刷完拿到新页面)才允许再刷。 */
function reloadFlag(): string {
  return `ogw:chunk-reloaded:${typeof __BUILD_TIME__ === "string" ? __BUILD_TIME__ : "dev"}`
}

export function reloadOnStaleChunk(): void {
  try {
    const flag = reloadFlag()
    if (sessionStorage.getItem(flag) === "1") return
    sessionStorage.setItem(flag, "1")
  } catch {
    // 拿不到 sessionStorage(隐私模式等):宁可少刷一次,也不能刷个没完
    return
  }
  location.reload()
}

/** Vite 的分包预加载失败事件:拦下,不让它冒成未捕获异常,改走自愈。在入口装一次。 */
export function installChunkRecovery(): void {
  window.addEventListener("vite:preloadError", (event) => {
    event.preventDefault()
    reloadOnStaleChunk()
  })
}

// 对组件类型本身做泛型(而不是对 props):调用方常写成 .then(m => ({ default: m[name] as ... })),
// 对 props 做泛型会把它推成 never
export function lazyRetry<T extends ComponentType<any>>(load: () => Promise<{ default: T }>) {
  return lazy(async () => {
    try {
      return await load()
    } catch (error) {
      reloadOnStaleChunk()
      throw error
    }
  })
}
