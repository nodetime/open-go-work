/** 钉钉接入卡片:未接入 -> 扫码 -> 已绑定 -> 策略切换 -> 手动凭证 -> 解绑,接口全 mock。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { DingtalkCard } from "@/components/DingtalkCard"

const api = vi.hoisted(() => ({
  fetchDingtalk: vi.fn(),
  startDingtalkRegister: vi.fn(),
  fetchDingtalkRegisterStatus: vi.fn(),
  cancelDingtalkRegister: vi.fn(),
  saveDingtalkPolicy: vi.fn(),
  bindDingtalkCredentials: vi.fn(),
  unbindDingtalk: vi.fn(),
}))
vi.mock("@/lib/dingtalkApi", () => api)
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const unbound = {
  bound: false, client_id: null, group_scope: "everyone", allowlist: [], connection: "stopped", connection_error: "",
}
const bound = {
  bound: true, client_id: "dingabc123456", group_scope: "everyone", allowlist: [],
  connection: "connected", connection_error: "",
}
const waiting = {
  state: "waiting", qr_url: "https://open-dev.dingtalk.com/openapp/registration/openClaw?user_code=AB",
  qr_image: "data:image/svg+xml;base64,AAA=", expires_in: 7200, error: "",
}

beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()))
afterEach(cleanup)

describe("DingtalkCard", () => {
  it("should show the QR with the OpenClaw wording heads-up after clicking scan", async () => {
    api.fetchDingtalk.mockResolvedValue(unbound)
    api.startDingtalkRegister.mockResolvedValue(waiting)
    render(<DingtalkCard />)
    fireEvent.click(await screen.findByRole("button", { name: "扫码创建机器人" }))
    expect(await screen.findByAltText("钉钉扫码二维码")).toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent("OpenClaw")
    expect(screen.getByRole("button", { name: "取消" })).toBeInTheDocument()
  })

  it("should offer regeneration when the code expired", async () => {
    api.fetchDingtalk.mockResolvedValue(unbound)
    api.startDingtalkRegister.mockResolvedValue({ ...waiting, state: "expired", qr_image: null, error: "二维码已过期,请重新生成" })
    render(<DingtalkCard />)
    fireEvent.click(await screen.findByRole("button", { name: "扫码创建机器人" }))
    expect(await screen.findByText("二维码已过期,请重新生成")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "重新生成" })).toBeInTheDocument()
  })

  it("should show bound facts and never any secret", async () => {
    api.fetchDingtalk.mockResolvedValue(bound)
    render(<DingtalkCard />)
    expect(await screen.findByText("已连接")).toBeInTheDocument()
    expect(screen.getByText("dingabc123456")).toBeInTheDocument()
    expect(screen.queryByText(/secret/i)).toBeNull()
  })

  it("should switch group scope immediately and reveal the allowlist editor with its id hint", async () => {
    api.fetchDingtalk.mockResolvedValue(bound)
    api.saveDingtalkPolicy.mockResolvedValue({ ...bound, group_scope: "allowlist" })
    render(<DingtalkCard />)
    fireEvent.click(await screen.findByLabelText("仅授权成员"))
    await waitFor(() => expect(api.saveDingtalkPolicy).toHaveBeenCalledWith("allowlist", []))
    expect(await screen.findByLabelText(/授权成员 ID/)).toBeInTheDocument()
    expect(screen.getByText(/拿不到 ID/)).toBeInTheDocument() // 告诉管理员去哪拿成员 ID
  })

  it("should reject malformed ids inline and save valid ones", async () => {
    const allow = { ...bound, group_scope: "allowlist" }
    api.fetchDingtalk.mockResolvedValue(allow)
    api.saveDingtalkPolicy.mockResolvedValue({ ...allow, allowlist: ["staff1"] })
    render(<DingtalkCard />)
    const box = await screen.findByLabelText(/授权成员 ID/)
    fireEvent.change(box, { target: { value: "中文名" } })
    fireEvent.click(screen.getByRole("button", { name: "保存名单" }))
    expect(await screen.findByText(/不是合法的成员 ID/)).toBeInTheDocument()
    expect(api.saveDingtalkPolicy).not.toHaveBeenCalled()
    fireEvent.change(box, { target: { value: "staff1" } })
    fireEvent.click(screen.getByRole("button", { name: "保存名单" }))
    await waitFor(() => expect(api.saveDingtalkPolicy).toHaveBeenCalledWith("allowlist", ["staff1"]))
  })

  it("should bind an existing app by credentials and show server errors inline", async () => {
    api.fetchDingtalk.mockResolvedValue(unbound)
    render(<DingtalkCard />)
    fireEvent.click(await screen.findByRole("button", { name: /手动填写凭证/ }))
    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: "x" } })
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Client ID")
    expect(api.bindDingtalkCredentials).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: "dingexisting12345" } })
    fireEvent.change(screen.getByLabelText("Client Secret"), { target: { value: "good-secret-value" } })
    api.bindDingtalkCredentials.mockRejectedValueOnce(new Error("凭证校验失败:clientSecret 不正确"))
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("clientSecret 不正确")

    api.bindDingtalkCredentials.mockResolvedValueOnce(bound)
    api.fetchDingtalk.mockResolvedValue(bound)
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    await waitFor(() => expect(api.bindDingtalkCredentials).toHaveBeenLastCalledWith("dingexisting12345", "good-secret-value"))
  })

  it("should ask for confirmation before unbinding", async () => {
    api.fetchDingtalk.mockResolvedValue(bound)
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
    render(<DingtalkCard />)
    fireEvent.click(await screen.findByRole("button", { name: "解绑" }))
    expect(api.unbindDingtalk).not.toHaveBeenCalled()
    confirm.mockReturnValue(true)
    api.unbindDingtalk.mockResolvedValue({ ok: true })
    fireEvent.click(screen.getByRole("button", { name: "解绑" }))
    await waitFor(() => expect(api.unbindDingtalk).toHaveBeenCalled())
    confirm.mockRestore()
  })
})
