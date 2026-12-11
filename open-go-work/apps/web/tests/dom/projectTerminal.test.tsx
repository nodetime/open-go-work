/** 项目级「打开终端」:服务器/可用远端项目可点,机器不可用时置灰并给原因。 */
import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { ProjectTerminalButton } from "@/pages/projects/ProjectTerminal"
import type { Project } from "@/lib/projectsApi"

afterEach(cleanup)

const project = (machine: Project["machine"]): Project => ({
  id: 7, sender: "", name: "p", cwd: "/w/p", executor: "cc", current: false,
  pack_count: 0, has_session: false, machine,
})

describe("ProjectTerminalButton", () => {
  it("should be enabled for a server project", () => {
    render(<ProjectTerminalButton project={project(null)} />)
    expect(screen.getByRole("button", { name: /打开终端/ })).toBeEnabled()
  })

  it("should be enabled for an available remote project", () => {
    render(
      <ProjectTerminalButton
        project={project({ id: "3", kind: "remote", name: "bj", online: true, availability: "available", reason: "" })}
      />,
    )
    expect(screen.getByRole("button", { name: /打开终端/ })).toBeEnabled()
  })

  it("should be disabled with the machine reason when the machine is readonly", () => {
    render(
      <ProjectTerminalButton
        project={project({ id: "3", kind: "remote", name: "bj", online: false, availability: "readonly", reason: "机器离线" })}
      />,
    )
    const button = screen.getByRole("button", { name: /打开终端/ })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute("title", "机器离线")
  })
})
