/** 微信卡:未绑定时只在标题行给一个「生成二维码」按钮,不占大块区域;点后才出码。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { WechatCard } from "@/components/WechatCard"
import type { StatusResponse } from "@/lib/api"

const api = vi.hoisted(() => ({ startLogin: vi.fn() }))
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  startLogin: api.startLogin,
}))
const shared = vi.hoisted(() => ({ rebind: vi.fn() }))
// settings/shared 会牵出依赖构建期常量的模块,这里整体替换成两个用到的函数
vi.mock("@/pages/settings/shared", () => ({
  rebind: shared.rebind,
  wechatCaption: (running: boolean) => (running ? "已绑定,机器人在线接单中" : "未绑定或已掉线,需要扫码重新登录"),
}))

const status = (state: string): StatusResponse =>
  ({ state, logged_in: state === "running", qrcode_url: null, last_error: null }) as unknown as StatusResponse

beforeEach(() => {
  api.startLogin.mockReset().mockResolvedValue({ ok: true, msg: "" })
  shared.rebind.mockReset()
})
afterEach(cleanup)

describe("WechatCard", () => {
  it("should offer one compact bind button when unbound, without the big bind box", () => {
    render(<WechatCard status={status("logged_out")} onChanged={() => {}} />)
    expect(screen.getByRole("button", { name: "绑定微信" })).toBeInTheDocument()
    expect(screen.queryByText("机器人微信未绑定")).toBeNull()
    expect(screen.queryByText("机器人微信未绑定")).toBeNull()
    expect(screen.queryByRole("img", { name: "登录二维码" })).toBeNull()
    expect(screen.queryByRole("button", { name: "解绑重登" })).toBeNull() // 没绑定,谈不上解绑
  })

  it("should start login and report back when bind is clicked", async () => {
    const onChanged = vi.fn()
    render(<WechatCard status={status("logged_out")} onChanged={onChanged} />)
    fireEvent.click(screen.getByRole("button", { name: "绑定微信" }))
    await waitFor(() => expect(api.startLogin).toHaveBeenCalled())
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it("should show the QR only while waiting for a scan", () => {
    render(<WechatCard status={status("login_wait")} onChanged={() => {}} />)
    expect(screen.getByRole("img", { name: "登录二维码" })).toBeInTheDocument()
    expect(screen.getByText("用要当机器人的微信号扫码")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "绑定微信" })).toBeNull()
  })

  it("should confirm scanning state in text", () => {
    render(<WechatCard status={status("login_scanned")} onChanged={() => {}} />)
    expect(screen.getByText("已扫码,确认中…")).toBeInTheDocument()
  })

  it("should show rebind only when running and never the QR", () => {
    render(<WechatCard status={status("running")} onChanged={() => {}} />)
    fireEvent.click(screen.getByRole("button", { name: "解绑重登" }))
    expect(shared.rebind).toHaveBeenCalled()
    expect(screen.queryByRole("button", { name: "绑定微信" })).toBeNull()
  })

  it("should show the start error inline and let the user retry", async () => {
    api.startLogin.mockResolvedValue({ ok: false, msg: "网关不可用" })
    render(<WechatCard status={status("error")} onChanged={() => {}} />)
    expect(screen.getByText("出错了,可重新绑定")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "绑定微信" }))
    expect(await screen.findByText("网关不可用")).toBeInTheDocument()
  })
})
