/** 侧栏(IA 九):图标轨角标、底部状态胶囊、内容栏的「运行中」表达。 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { MemoryRouter } from "react-router-dom"
import { SideRail } from "@/components/SideRail"
import { SidebarStatus } from "@/components/SidebarStatus"
import { SessionPane } from "@/components/SessionPane"
import type { Project } from "@/lib/projectsApi"

const sessionsApi = vi.hoisted(() => ({ fetchSessions: vi.fn(), deleteSession: vi.fn() }))
const machinesApi = vi.hoisted(() => ({ fetchMachines: vi.fn() }))
const projectsApi = vi.hoisted(() => ({ deleteProject: vi.fn() }))
vi.mock("@/lib/sessionsApi", () => sessionsApi)
vi.mock("@/lib/machinesApi", () => machinesApi)
vi.mock("@/lib/projectsApi", () => projectsApi)

beforeEach(() => {
  sessionsApi.fetchSessions.mockImplementation(async (pid: number) =>
    pid === 1
      ? [
          { id: 10, project_id: 1, title: "过程展示验收", cc_session_id: "cc-run", updated_at: new Date().toISOString() },
          { id: 11, project_id: 1, title: "1111", cc_session_id: "cc-idle", updated_at: new Date().toISOString() },
        ]
      : [{ id: 12, project_id: 2, title: "订单导出排查", cc_session_id: "cc-wait", updated_at: new Date().toISOString() }],
  )
  machinesApi.fetchMachines.mockResolvedValue([])
  localStorage.clear()
})
afterEach(cleanup)

const project = (id: number, name: string, machine: Project["machine"]): Project => ({
  id, sender: "", name, cwd: "/w", executor: "cc", current: false, pack_count: 0, has_session: false, machine,
})

describe("SideRail", () => {
  it("should show the active count on the projects icon with a tooltip that names both states", () => {
    render(<SideRail view="messages" onSwitch={() => {}} activity={{ running: 2, waiting: 1, active: 3 }} />)
    expect(screen.getByText("3")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "项目" }).textContent).toContain("2 个会话运行中,1 个等你审批")
  })

  it("should show no badge when nothing is active and switch view on click", () => {
    const onSwitch = vi.fn()
    render(<SideRail view="projects" onSwitch={onSwitch} activity={{ running: 0, waiting: 0, active: 0 }} />)
    expect(screen.queryByText("0")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "机器" }))
    expect(onSwitch).toHaveBeenCalledWith("machines")
    expect(screen.getByRole("button", { name: "项目" })).toHaveAttribute("aria-current", "page")
  })
})

describe("SidebarStatus", () => {
  it("should collapse health into one pill and reveal per-lamp details on click", () => {
    render(
      <SidebarStatus
        botRunning
        uptimeText="3 分钟"
        lamps={[{ key: "微信通道", ok: false, note: "离线" }, { key: "OSS 交付", ok: true, note: "" }]}
      />,
    )
    expect(screen.getByText("1 项需关注")).toBeInTheDocument()
    expect(screen.queryByText("微信通道")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /1 项需关注/ }))
    expect(screen.getByText("微信通道")).toBeInTheDocument()
    expect(screen.getByText("已运行 3 分钟")).toBeInTheDocument()
  })
})

describe("SessionPane", () => {
  const renderPane = (activity = { running: ["cc-run", "cc-wait"], waiting: ["cc-wait"] }) =>
    render(
      <MemoryRouter>
        <SessionPane
          projects={[
            project(1, "open-go-work", null),
            project(2, "shop-api", { id: "3", kind: "remote", name: "bj-node", online: true, availability: "available", reason: "" }),
          ]}
          activePid={1}
          activeCc="cc-idle"
          activity={activity}
          onNewProject={() => {}}
        />
      </MemoryRouter>,
    )

  it("should group projects under machines and mark running and waiting sessions", async () => {
    renderPane()
    await screen.findByText("过程展示验收")
    // 机器名同时出现在筛选芯片与分组标题
    expect(screen.getAllByText("服务器")).toHaveLength(2)
    expect(screen.getAllByText("bj-node")).toHaveLength(2)
    expect(screen.getAllByText("运行中").length).toBeGreaterThan(0) // 会话行右侧提示
    expect(screen.getByText("待审批")).toBeInTheDocument()
    // 运行数向上汇总:项目行与机器行都看得到
    expect(screen.getAllByText("1 进行")).toHaveLength(2) // 两个项目各有一个进行中/待审批
    expect(screen.getByText("1 运行中")).toBeInTheDocument() // 服务器行
    expect(screen.getByText("1 待审批")).toBeInTheDocument() // bj-node 行
  })

  it("should raise a pending-approval strip that replaces the old recent list", async () => {
    renderPane()
    await screen.findAllByText("订单导出排查")
    expect(screen.getByText(/待你处理 · 1/)).toBeInTheDocument()
    expect(screen.queryByText("最近")).toBeNull()
  })

  it("should filter by search text and keep matching sessions only", async () => {
    renderPane()
    await screen.findByText("过程展示验收")
    fireEvent.change(screen.getByLabelText("搜索项目或会话"), { target: { value: "订单" } })
    await waitFor(() => expect(screen.queryByText("过程展示验收")).toBeNull())
    expect(screen.getAllByText("订单导出排查").length).toBeGreaterThan(0)
  })

  it("should open the new menu with chat and project entries", async () => {
    renderPane()
    await screen.findByText("过程展示验收")
    fireEvent.click(screen.getByRole("button", { name: /新建$/ }))
    expect(screen.getByRole("menuitem", { name: "新建聊天" })).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: /新建项目/ })).toBeInTheDocument()
  })
})
