/** 飞书接入卡片:未接入 -> 扫码 -> 已绑定 -> 策略切换 -> 解绑,接口全 mock。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { FeishuCard } from "@/components/FeishuCard"

const api = vi.hoisted(() => ({
  fetchFeishu: vi.fn(),
  startRegister: vi.fn(),
  bindCredentials: vi.fn(),
  checkVoice: vi.fn(),
  fetchRegisterStatus: vi.fn(),
  cancelRegister: vi.fn(),
  savePolicy: vi.fn(),
  unbindFeishu: vi.fn(),
}))
vi.mock("@/lib/feishuApi", () => api)
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const unbound = {
  bound: false, app_id: null, brand: null, owner_open_id: null,
  group_scope: "everyone", allowlist: [], connection: "stopped", connection_error: "",
}
const bound = {
  bound: true, app_id: "cli_abc", brand: "feishu", owner_open_id: "ou_owner",
  group_scope: "everyone", allowlist: [], connection: "connected", connection_error: "",
}
const waiting = {
  state: "waiting", qr_url: "https://open.feishu.cn/page/launcher?user_code=X",
  qr_image: "data:image/svg+xml;base64,AAA=", expires_in: 3600, error: "",
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset())
})
afterEach(cleanup)

describe("FeishuCard", () => {
  it("should offer scan-to-connect and show the QR with instruction after clicking", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    api.startRegister.mockResolvedValue(waiting)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "扫码创建新机器人" }))
    expect(await screen.findByAltText("飞书扫码二维码")).toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent("扫一扫")
    expect(screen.getByRole("button", { name: "取消" })).toBeInTheDocument()
  })

  it("should show expired state with a regenerate button", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    api.startRegister.mockResolvedValue({ ...waiting, state: "expired", qr_image: null, error: "二维码已过期,请重新生成" })
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "扫码创建新机器人" }))
    expect(await screen.findByText("二维码已过期,请重新生成")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "重新生成" })).toBeInTheDocument()
  })

  it("should show bound facts, connection badge and never any secret", async () => {
    api.fetchFeishu.mockResolvedValue(bound)
    render(<FeishuCard />)
    expect(await screen.findByText("已连接")).toBeInTheDocument()
    expect(screen.getByText("cli_abc")).toBeInTheDocument()
    expect(screen.getByText("ou_owner")).toBeInTheDocument()
    expect(screen.queryByText(/secret/i)).toBeNull()
    expect(screen.getByRole("button", { name: "检测语音识别" })).toBeInTheDocument()
  })

  it("should switch group scope immediately and reveal the allowlist editor", async () => {
    api.fetchFeishu.mockResolvedValue(bound)
    api.savePolicy.mockResolvedValue({ ...bound, group_scope: "allowlist" })
    render(<FeishuCard />)
    fireEvent.click(await screen.findByLabelText("仅授权成员"))
    await waitFor(() => expect(api.savePolicy).toHaveBeenCalledWith("allowlist", []))
    expect(await screen.findByLabelText(/授权成员 open_id/)).toBeInTheDocument()
  })

  it("should reject non open-id entries inline and save valid ones", async () => {
    const allow = { ...bound, group_scope: "allowlist" }
    api.fetchFeishu.mockResolvedValue(allow)
    api.savePolicy.mockResolvedValue({ ...allow, allowlist: ["ou_a"] })
    render(<FeishuCard />)
    const box = await screen.findByLabelText(/授权成员 open_id/)
    fireEvent.change(box, { target: { value: "wxid_bad" } })
    fireEvent.click(screen.getByRole("button", { name: "保存名单" }))
    expect(await screen.findByText(/不像飞书 open_id/)).toBeInTheDocument()
    expect(api.savePolicy).not.toHaveBeenCalled()
    fireEvent.change(box, { target: { value: "ou_a" } })
    fireEvent.click(screen.getByRole("button", { name: "保存名单" }))
    await waitFor(() => expect(api.savePolicy).toHaveBeenCalledWith("allowlist", ["ou_a"]))
  })

  it("should ask for confirmation before unbinding", async () => {
    api.fetchFeishu.mockResolvedValue(bound)
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "解绑" }))
    expect(confirm).toHaveBeenCalled()
    expect(api.unbindFeishu).not.toHaveBeenCalled()
    confirm.mockReturnValue(true)
    api.unbindFeishu.mockResolvedValue({ ok: true })
    fireEvent.click(screen.getByRole("button", { name: "解绑" }))
    await waitFor(() => expect(api.unbindFeishu).toHaveBeenCalled())
    confirm.mockRestore()
  })

  it("should open an App ID panel for existing bots and start with the typed id", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    api.startRegister.mockResolvedValue(waiting)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "选择已有机器人" }))
    expect(screen.getByText(/创建飞书智能体应用/)).toBeInTheDocument() // 提前告知落地页标题,免得误会
    fireEvent.change(screen.getByLabelText(/App ID.可选/), { target: { value: "cli_a1b2c3d4e5f6g7h8" } })
    fireEvent.click(screen.getByRole("button", { name: "生成二维码" }))
    await waitFor(() => expect(api.startRegister).toHaveBeenCalledWith("existing", "cli_a1b2c3d4e5f6g7h8"))
  })

  it("should allow starting the existing-bot flow without an id and reject a malformed one", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    api.startRegister.mockResolvedValue(waiting)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "选择已有机器人" }))
    fireEvent.change(screen.getByLabelText(/App ID.可选/), { target: { value: "junk" } })
    fireEvent.click(screen.getByRole("button", { name: "生成二维码" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("cli_")
    expect(api.startRegister).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText(/App ID.可选/), { target: { value: "" } })
    fireEvent.click(screen.getByRole("button", { name: "生成二维码" }))
    await waitFor(() => expect(api.startRegister).toHaveBeenCalledWith("existing", undefined))
  })

  it("should start the create flow with create mode", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    api.startRegister.mockResolvedValue(waiting)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "扫码创建新机器人" }))
    await waitFor(() => expect(api.startRegister).toHaveBeenCalledWith("create", undefined))
  })

  it("should bind an existing bot by credentials and show server-side errors inline", async () => {
    api.fetchFeishu.mockResolvedValue(unbound)
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: /手动填写凭证/ }))
    fireEvent.change(screen.getByLabelText("App ID"), { target: { value: "bad" } })
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("App ID")
    expect(api.bindCredentials).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText("App ID"), { target: { value: "cli_a1b2c3d4e5f6g7h8" } })
    fireEvent.change(screen.getByLabelText("App Secret"), { target: { value: "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE" } })
    api.bindCredentials.mockRejectedValueOnce(new Error("凭证校验失败:app_id is invalid"))
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("app_id is invalid")

    api.bindCredentials.mockResolvedValueOnce({ ...bound })
    api.fetchFeishu.mockResolvedValue(bound)
    fireEvent.click(screen.getByRole("button", { name: "校验并绑定" }))
    await waitFor(() =>
      expect(api.bindCredentials).toHaveBeenLastCalledWith({
        app_id: "cli_a1b2c3d4e5f6g7h8",
        app_secret: "Zk3pQ9wLx7VbN2mTr8YdH5cJf1GsA4uE",
        owner_open_id: "",
        brand: "feishu",
      }),
    )
  })

  it("should explain zero quota and offer third-party setup snippets", async () => {
    api.fetchFeishu.mockResolvedValue(bound)
    api.checkVoice.mockResolvedValue({
      state: "quota", detail: "code=99991400", permission_url: "",
      hint: "飞书语音识别在当前租户额度为 0(飞书官方文档写明免费版不支持)。",
    })
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "检测语音识别" }))
    expect(await screen.findByText("飞书语音识别额度为 0")).toBeInTheDocument()
    expect(screen.getByText(/免费版不支持/)).toBeInTheDocument()
    expect(screen.getByText(/OGW_STT_BASE_URL=https:\/\/api\.groq\.com/)).toBeInTheDocument()
  })

  it("should show a grant link for missing permission and nothing to set up when ok", async () => {
    api.fetchFeishu.mockResolvedValue(bound)
    api.checkVoice.mockResolvedValueOnce({
      state: "permission", detail: "", hint: "机器人缺少飞书权限",
      permission_url: "https://open.feishu.cn/app/cli_x/auth?q=speech_to_text:speech",
    })
    render(<FeishuCard />)
    fireEvent.click(await screen.findByRole("button", { name: "检测语音识别" }))
    const link = await screen.findByRole("link", { name: "点此开通权限" })
    expect(link).toHaveAttribute("href", expect.stringContaining("open.feishu.cn/app/cli_x/auth"))

    api.checkVoice.mockResolvedValueOnce({ state: "ok", detail: "", hint: "", permission_url: "" })
    fireEvent.click(screen.getByRole("button", { name: "检测语音识别" }))
    expect(await screen.findByText("语音识别可用")).toBeInTheDocument()
    expect(screen.queryByText(/改用第三方语音识别/)).toBeNull()
  })
})
