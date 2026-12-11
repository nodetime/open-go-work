// 新前端工具链烟测:一次验证 DOM 测试管线(testing-library + jsdom)
// 与四个新 runtime 包(motion/cmdk/react-virtual/mermaid)真实可用。
// react-virtual/mermaid 只验 import 面:jsdom 无布局,virtualizer 渲染
// 与 mermaid 出图放到真接线(消息列表虚拟化、markdown 图表)时实测。
import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { Command, CommandItem } from "cmdk"
import { motion } from "motion/react"
import mermaid from "mermaid"
import { useVirtualizer } from "@tanstack/react-virtual"

describe("前端 AI 友好化工具链", () => {
  it("motion:组件能挂载并渲染内容", () => {
    render(<motion.div animate={{ opacity: 1 }}>动画锚点</motion.div>)
    expect(screen.getByText("动画锚点")).toBeInTheDocument()
  })

  it("cmdk:命令面板项可渲染", () => {
    render(
      <Command>
        <CommandItem value="jump">跳转会话</CommandItem>
      </Command>,
    )
    expect(screen.getByText("跳转会话")).toBeInTheDocument()
  })

  it("react-virtual:useVirtualizer 可用", () => {
    expect(typeof useVirtualizer).toBe("function")
  })

  it("mermaid:render 接口可用", () => {
    expect(typeof mermaid.render).toBe("function")
  })
})
