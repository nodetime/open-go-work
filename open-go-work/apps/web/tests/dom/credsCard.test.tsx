/** 凭证配置中心:内置三件只能更换;手动新建的凭证可新建、更换、删除。值只进不出。 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { CredsCard } from "@/components/CredsCard"

vi.mock("@/lib/api", () => ({
  getKey: () => "k",
  NeedKeyError: class NeedKeyError extends Error {},
}))

type Json = Record<string, unknown>
let creds: Json[]
let calls: { url: string; method: string; body?: Json }[]

function installFetch() {
  calls = []
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET"
      const body = init?.body ? (JSON.parse(String(init.body)) as Json) : undefined
      calls.push({ url, method, body })
      if (url === "/api/creds" && method === "GET") return json({ creds })
      if (url === "/api/creds" && method === "POST") {
        const key = String(body?.env_key || "CRED_GROQ_KEY")
        creds = [...creds, { name: `custom:${key}`, label: String(body?.label), env_key: key, custom: true, masked: "gsk_****3456" }]
        return json({ ok: true, name: `custom:${key}`, msg: "已创建" })
      }
      if (method === "PUT" && url.endsWith("/probe")) return json({ ok: true })
      if (method === "POST" && url.endsWith("/test"))
        return json({ state: "ok", detail: "HTTP 200,凭证有效" })
      if (method === "DELETE") {
        creds = creds.filter((c) => c.name !== decodeURIComponent(url.split("/api/creds/")[1] ?? ""))
        return json({ ok: true })
      }
      return json({ ok: true, msg: "已保存" })
    }),
  )
}
const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } })

beforeEach(() => {
  creds = [
    { name: "zhipu_key", label: "智谱 API key", custom: false, masked: "" },
    { name: "custom:OLD_KEY", label: "旧凭证", env_key: "OLD_KEY", custom: true, masked: "abcd****wxyz", probe: null },
    {
      name: "custom:PROBED_KEY", label: "已配测活", env_key: "PROBED_KEY", custom: true, masked: "wxyz****abcd",
      probe: { url: "https://api.example.com/v1/models", method: "GET", auth: "bearer", auth_name: "" },
    },
  ]
  installFetch()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("CredsCard", () => {
  it("should offer delete on every custom credential but not on built-in ones", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    expect(screen.getAllByRole("button", { name: /^删除/ })).toHaveLength(2)
    expect(screen.getByText("智谱 API key")).toBeInTheDocument()
  })

  it("should create a credential from name and value and never show the value afterwards", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "Groq Key" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "gsk_abcdef123456" } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.url === "/api/creds")?.body).toEqual({
        label: "Groq Key",
        value: "gsk_abcdef123456",
      }),
    )
    expect(await screen.findByText("gsk_****3456")).toBeInTheDocument()
    expect(screen.queryByText("gsk_abcdef123456")).toBeNull()
  })

  it("should block empty name or value before calling the server", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    expect(screen.getByRole("button", { name: "创建" })).toBeDisabled()
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "x" } })
    expect(screen.getByRole("button", { name: "创建" })).toBeDisabled()
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0)
  })

  it("should show the server error when the name is already taken", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if ((init?.method ?? "GET") === "POST" && url === "/api/creds")
          return json({ detail: "已存在同名凭证:groq-key" }, 409)
        return json({ creds })
      }),
    )
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "Groq Key" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "v".repeat(12) } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    expect(await screen.findByText(/已存在同名凭证/)).toBeInTheDocument()
  })

  it("should confirm before deleting and then remove the row", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
    render(<CredsCard />)
    const oldRow = (await screen.findByText("旧凭证")).closest("li") as HTMLElement
    fireEvent.click(within(oldRow).getByRole("button", { name: /删除/ }))
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("旧凭证"))
    expect(calls.some((c) => c.method === "DELETE")).toBe(false)
    confirm.mockReturnValue(true)
    fireEvent.click(within(oldRow).getByRole("button", { name: /删除/ }))
    await waitFor(() => expect(screen.queryByText("旧凭证")).toBeNull())
    expect(calls.find((c) => c.method === "DELETE")?.url).toBe("/api/creds/custom%3AOLD_KEY")
    confirm.mockRestore()
  })

  it("should offer 测活 only for custom credentials that have a probe configured", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    const noProbe = screen.getByText("旧凭证").closest("li") as HTMLElement
    const withProbe = screen.getByText("已配测活").closest("li") as HTMLElement
    expect(within(noProbe).queryByRole("button", { name: /^测活$/ })).toBeNull()
    expect(within(noProbe).getByRole("button", { name: /测活设置/ })).toBeInTheDocument()
    expect(within(withProbe).getByRole("button", { name: /^测活$/ })).toBeInTheDocument()
  })

  it("should run the probe and show the three-state result", async () => {
    render(<CredsCard />)
    const row = (await screen.findByText("已配测活")).closest("li") as HTMLElement
    fireEvent.click(within(row).getByRole("button", { name: /^测活$/ }))
    expect(await within(row).findByText("有效")).toBeInTheDocument()
    expect(within(row).getByText(/凭证有效/)).toBeInTheDocument()
    expect(calls.some((c) => c.url === "/api/creds/custom%3APROBED_KEY/test" || c.url === "/api/creds/custom:PROBED_KEY/test")).toBe(true)
  })

  it("should create with a probe config built from a preset", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "Groq Key" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "gsk_abcdef123456" } })
    fireEvent.click(screen.getByRole("button", { name: "Groq" }))
    expect(screen.getByLabelText("测试地址")).toHaveValue("https://api.groq.com/openai/v1/models")
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.url === "/api/creds")?.body).toEqual({
        label: "Groq Key",
        value: "gsk_abcdef123456",
        probe: { url: "https://api.groq.com/openai/v1/models", method: "GET", auth: "bearer", auth_name: "" },
      }),
    )
  })

  it("should not send a probe when the url is left empty", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "plain" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "v".repeat(12) } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/creds")).toBe(true))
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/creds")?.body).toEqual({
      label: "plain",
      value: "v".repeat(12),
    })
  })

  it("should block http urls and missing header names client-side", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "x" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "v".repeat(12) } })
    fireEvent.change(screen.getByLabelText("测试地址"), { target: { value: "http://api.example.com/x" } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("https")
    fireEvent.change(screen.getByLabelText("测试地址"), { target: { value: "https://api.example.com/x" } })
    fireEvent.change(screen.getByLabelText("鉴权方式"), { target: { value: "header" } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("名字")
    expect(calls.filter((c) => c.method === "POST" && c.url === "/api/creds")).toHaveLength(0)
  })

  it("should save and clear a probe on an existing credential", async () => {
    render(<CredsCard />)
    const row = (await screen.findByText("旧凭证")).closest("li") as HTMLElement
    fireEvent.click(within(row).getByRole("button", { name: /测活设置/ }))
    fireEvent.change(within(row).getByLabelText("测试地址"), { target: { value: "https://api.example.com/v1/models" } })
    fireEvent.click(within(row).getByRole("button", { name: "保存测活设置" }))
    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT")
      expect(put?.url).toBe("/api/creds/custom%3AOLD_KEY/probe")
      expect(put?.body).toEqual({
        probe: { url: "https://api.example.com/v1/models", method: "GET", auth: "bearer", auth_name: "" },
      })
    })
    const probed = (await screen.findByText("已配测活")).closest("li") as HTMLElement
    fireEvent.click(within(probed).getByRole("button", { name: /测活设置/ }))
    fireEvent.click(within(probed).getByRole("button", { name: "清除测活" }))
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({ probe: null }))
  })

  it("should show each custom credential with its environment variable name", async () => {
    render(<CredsCard />)
    const row = (await screen.findByText("旧凭证")).closest("li") as HTMLElement
    expect(within(row).getByText("OLD_KEY")).toBeInTheDocument()
  })

  it("should send the typed env name uppercased, and omit it when left blank", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "语音 key" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "gsk_abcdef123456" } })
    expect(screen.getByLabelText("环境变量名")).toHaveAttribute("placeholder", expect.stringContaining("自动生成"))
    fireEvent.change(screen.getByLabelText("环境变量名"), { target: { value: "ogw stt api key" } })
    expect(screen.getByLabelText("环境变量名")).toHaveValue("OGW_STT_API_KEY")
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.url === "/api/creds")?.body).toEqual({
        label: "语音 key",
        env_key: "OGW_STT_API_KEY",
        value: "gsk_abcdef123456",
      }),
    )
  })

  it("should fill name and env name from a suggestion chip", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.click(screen.getByRole("button", { name: "OGW_STT_API_KEY" }))
    expect(screen.getByLabelText("环境变量名")).toHaveValue("OGW_STT_API_KEY")
    expect(screen.getByLabelText("凭证名称")).toHaveValue("语音识别 key")
  })

  it("should block an invalid env name before calling the server", async () => {
    render(<CredsCard />)
    await screen.findByText("旧凭证")
    fireEvent.click(screen.getByRole("button", { name: /新建凭证/ }))
    fireEvent.change(screen.getByLabelText("凭证名称"), { target: { value: "x" } })
    fireEvent.change(screen.getByLabelText("凭证值"), { target: { value: "v".repeat(12) } })
    fireEvent.change(screen.getByLabelText("环境变量名"), { target: { value: "1ABC" } })
    fireEvent.click(screen.getByRole("button", { name: "创建" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("字母开头")
    expect(calls.filter((c) => c.method === "POST" && c.url === "/api/creds")).toHaveLength(0)
  })
})
