/** 执行指示行:IM 任务写清渠道(飞书任务 / 微信任务);没有 IM 任务时是通用提示。 */
import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { ExecIndicator } from "@/pages/chat/shared"

afterEach(cleanup)

describe("ExecIndicator", () => {
  it("should name the Feishu channel for a Feishu task", () => {
    render(<ExecIndicator busy imTask={{ text: "测试 你能做什么", channel: "feishu" }} />)
    expect(screen.getByText("(飞书任务:测试 你能做什么)")).toBeInTheDocument()
    expect(screen.queryByText(/微信任务/)).toBeNull()
  })

  it("should name the DingTalk channel for a DingTalk task", () => {
    render(<ExecIndicator busy imTask={{ text: "查订单", channel: "dingtalk" }} />)
    expect(screen.getByText("(钉钉任务:查订单)")).toBeInTheDocument()
  })

  it("should name the WeChat channel for a WeChat task", () => {
    render(<ExecIndicator busy imTask={{ text: "测试 你能做什么", channel: "ilink" }} />)
    expect(screen.getByText("(微信任务:测试 你能做什么)")).toBeInTheDocument()
  })

  it("should treat a task without channel as WeChat for old backends", () => {
    render(<ExecIndicator busy imTask={{ text: "旧后端" }} />)
    expect(screen.getByText("(微信任务:旧后端)")).toBeInTheDocument()
  })

  it("should show the generic hint when no IM task is running", () => {
    render(<ExecIndicator busy imTask={null} />)
    expect(screen.getByText("(长任务可能需要几分钟)")).toBeInTheDocument()
  })
})
