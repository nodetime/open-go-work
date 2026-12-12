/** IM 页:通道区挂三张卡,会话清单可按渠道筛选/搜索,空/错/载入态各有说法。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ImPage } from "@/pages/ImPage"

const api = vi.hoisted(() => ({
  fetchImEndpoints: vi.fn(),
  fetchFeishu: vi.fn(),
  fetchDingtalk: vi.fn(),
}))
vi.mock("@/lib/imApi", () => ({ fetchImEndpoints: api.fetchImEndpoints }))
vi.mock("@/lib/feishuApi", () => ({ fetchFeishu: api.fetchFeishu }))
vi.mock("@/lib/dingtalkApi", () => ({ fetchDingtalk: api.fetchDingtalk }))
vi.mock("@/components/FeishuCard", () => ({ FeishuCard: () => <div>飞书卡片</div> }))
vi.mock("@/components/DingtalkCard", () => ({ DingtalkCard: () => <div>钉钉卡片</div> }))
vi.mock("@/components/WechatCard", () => ({ WechatCard: () => <div>微信卡片</div> }))
vi.mock("@/hooks/useHubSocket", () => ({ onHubChange: () => () => {} }))

const rows = [
  { sender: "dingtalk:g:cidA", channel: "dingtalk", kind: "group", display_name: "研发群",
    project: { id: 1, name: "官网" }, last_active: "2026-12-12 10:00" },
  { sender: "feishu:oc_1", channel: "feishu", kind: "", display_name: "",
    project: null, last_active: null },
  { sender: "wxid_a", channel: "ilink", kind: "p2p", display_name: "老王",
    project: { id: 2, name: "博客" }, last_active: "2026-12-11 09:30" },
]

/** 摘要条的格子(带 aria-expanded);与下方清单的筛选按钮(aria-pressed)同名,按属性区分 */
const tile = (name: string): HTMLElement => {
  const hit = screen.getAllByRole("button").find((b) => b.hasAttribute("aria-expanded") && b.textContent?.includes(name))
  if (!hit) throw new Error(`没有「${name}」格子`)
  return hit
}

const renderPage = (active = true) => render(<ImPage status={null} onChanged={() => {}} active={active} />)

beforeEach(() => {
  api.fetchImEndpoints.mockReset()
  api.fetchFeishu.mockReset().mockResolvedValue({ bound: true, connection: "connected", connection_error: "" })
  api.fetchDingtalk.mockReset().mockResolvedValue({ bound: false, connection: "stopped", connection_error: "" })
})
afterEach(cleanup)

describe("ImPage", () => {
  it("should keep channel cards collapsed so the conversation list is visible first", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    renderPage()
    expect(screen.queryByText("微信卡片")).toBeNull()
    expect(screen.queryByText("飞书卡片")).toBeNull()
    expect(screen.queryByText("钉钉卡片")).toBeNull()
    expect(await screen.findByText("研发群")).toBeInTheDocument()
  })

  it("should summarize each channel on one line with its connection state", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    renderPage()
    const wechat = tile("微信")
    expect(wechat).toHaveTextContent("未绑定或离线")
    await waitFor(() => expect(tile("飞书")).toHaveTextContent("已连接"))
    await waitFor(() => expect(tile("钉钉")).toHaveTextContent("未接入"))
  })

  it("should expand one channel card at a time and collapse it on second click", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    renderPage()
    const wechat = tile("微信")
    fireEvent.click(wechat)
    expect(screen.getByText("微信卡片")).toBeInTheDocument()
    expect(wechat).toHaveAttribute("aria-expanded", "true")
    fireEvent.click(tile("飞书"))
    expect(screen.queryByText("微信卡片")).toBeNull() // 一次只展开一张,不把页面重新顶长
    expect(screen.getByText("飞书卡片")).toBeInTheDocument()
    fireEvent.click(tile("飞书"))
    expect(screen.queryByText("飞书卡片")).toBeNull()
  })

  it("should show title, kind, project and activity per row, with honest placeholders", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    renderPage()
    expect(await screen.findByText("研发群")).toBeInTheDocument()
    expect(screen.getByText("群聊")).toBeInTheDocument()
    expect(screen.getByText("官网")).toBeInTheDocument()
    expect(screen.getByText("oc_1")).toBeInTheDocument() // 没有名称就显示裸 ID
    expect(screen.getByText("未指定")).toBeInTheDocument()
    expect(screen.getByText("暂无消息")).toBeInTheDocument()
  })

  it("should filter by channel and by search text", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    renderPage()
    await screen.findByText("研发群")
    fireEvent.click(screen.getByRole("button", { name: /飞书 1/ }))
    expect(screen.queryByText("研发群")).toBeNull()
    expect(screen.getByText("oc_1")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /全部 3/ }))
    fireEvent.change(screen.getByLabelText("搜索会话"), { target: { value: "博客" } })
    expect(screen.getByText("老王")).toBeInTheDocument()
    expect(screen.queryByText("研发群")).toBeNull()
    fireEvent.change(screen.getByLabelText("搜索会话"), { target: { value: "不存在的" } })
    expect(screen.getByText("没有符合条件的会话")).toBeInTheDocument()
  })

  it("should explain how conversations appear when there are none", async () => {
    api.fetchImEndpoints.mockResolvedValue([])
    renderPage()
    expect(await screen.findByText(/还没有会话/)).toBeInTheDocument()
  })

  it("should show the failure instead of an empty list when loading fails", async () => {
    api.fetchImEndpoints.mockImplementation(() => Promise.reject(new Error("HTTP 500")))
    renderPage()
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 500")
  })

  it("should not fetch while the page is hidden and fetch once it becomes active", async () => {
    api.fetchImEndpoints.mockResolvedValue(rows)
    const { rerender } = renderPage(false)
    expect(api.fetchImEndpoints).not.toHaveBeenCalled()
    rerender(<ImPage status={null} onChanged={() => {}} active />)
    await waitFor(() => expect(api.fetchImEndpoints).toHaveBeenCalledTimes(1))
  })
})
