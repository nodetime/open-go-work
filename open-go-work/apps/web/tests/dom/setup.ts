// jest-dom 断言扩展(toBeInTheDocument 等)挂到 vitest 上
import "@testing-library/jest-dom/vitest"

// jsdom 没有 ResizeObserver(cmdk/radex 弹层依赖):无行为 stub——
// DOM 测试不测真实布局,只需要存在
class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}
// @ts-expect-error 测试环境全局注入
globalThis.ResizeObserver = globalThis.ResizeObserver ?? RO

// jsdom 也没有 scrollIntoView(cmdk 选中项滚入视图用):无行为 stub
// @ts-expect-error 同上
Element.prototype.scrollIntoView = Element.prototype.scrollIntoView ?? (() => {})
