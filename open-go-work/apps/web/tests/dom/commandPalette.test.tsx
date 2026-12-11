/** CommandPalette(Ctrl+K 全局面板)用例:三组数据渲染、选择动作、
 *  打开才拉数据(网络 mock)。cmdk 的键盘/过滤是库行为,这里只测接线。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { CommandPalette } from "@/components/CommandPalette"

const sessionsApi = vi.hoisted(() => ({
  fetchSessions: vi.fn(),
}))
const commandsApi = vi.hoisted(() => ({
  fetchCommands: vi.fn(),
}))
vi.mock("@/lib/sessionsApi", () => sessionsApi)
vi.mock("@/lib/commandsApi", () => commandsApi)
const pushMock = vi.fn()
vi.mock("react-router-dom", async (importOriginal) => {
  const real = await importOriginal<typeof import("react-router-dom")>()
  return { ...real, useNavigate: () => pushMock }
})

beforeEach(() => {
  sessionsApi.fetchSessions.mockResolvedValue([
    { id: 7, title: "事件线", cc_session_id: "abc12345-xxxx", is_current: true, model_alias: null },
  ])
  commandsApi.fetchCommands.mockResolvedValue([
    { name: "copy:title", pack: "copywriting", description: "写标题", kind: "skill" },
  ])
  pushMock.mockClear()
})
afterEach(cleanup)

const mk = (open = true) =>
  render(
    <CommandPalette
      open={open}
      onOpenChange={() => {}}
      projects={[{ id: 1, name: "默认" }]}
      currentPid={1}
    />,
  )

describe("CommandPalette", () => {
  it("打开即拉会话与指令(当前项目)", () => {
    mk()
    expect(sessionsApi.fetchSessions).toHaveBeenCalledWith(1)
    expect(commandsApi.fetchCommands).toHaveBeenCalledWith(1)
  })

  it("三组渲染:视图 / 会话 / 指令与技能", async () => {
    mk()
    expect(screen.getByText("项目")).toBeTruthy()
    expect(screen.getByText("管理与设置")).toBeTruthy()
    await waitFor(() => expect(screen.getByText(/事件线/)).toBeTruthy())
    expect(screen.getByText("/plan")).toBeTruthy()
    expect(
      screen.getByText((_, el) => el?.textContent === "#copywriting:copy:title"),
    ).toBeTruthy()
  })

  it("选会话→深链跳转并关面板", async () => {
    const close = vi.fn()
    render(
      <CommandPalette
        open
        onOpenChange={close}
        projects={[{ id: 1, name: "默认" }]}
        currentPid={1}
      />,
    )
    await waitFor(() => expect(screen.getByText(/事件线/)).toBeTruthy())
    fireEvent.click(screen.getByText(/事件线/))
    expect(pushMock).toHaveBeenCalledWith("/projects/1/s/abc12345-xxxx")
    expect(close).toHaveBeenCalled()
  })

  it("选指令→广播 ogw:prefill 预填事件", () => {
    const events: string[] = []
    window.addEventListener("ogw:prefill", (e) =>
      events.push((e as CustomEvent<{ text: string }>).detail.text))
    mk()
    fireEvent.click(screen.getByText("/plan"))
    expect(events).toEqual(["/plan "])
  })
})
