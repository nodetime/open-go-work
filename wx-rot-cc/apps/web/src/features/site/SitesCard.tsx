/** 项目站点卡片(ADR-013):列表/状态灯/发布表单/暂停恢复删除钮。
 *  API 未上线(404/500)或未装配时以错误/空态兜底,不炸项目详情页。 */
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { deleteSite, fetchSites, pauseSite, probeSite, publishSite, resumeSite } from "@/features/site/api"
import { parseSitePort, siteStatusMeta, siteUrl, type SiteItem } from "@/features/site/meta"
import { cn } from "@/lib/utils"
import { Activity, Globe, Plus, RefreshCw } from "lucide-react"
import { useCallback, useEffect, useState } from "react"

const EMPTY_FORM = { name: "", dir: ".", cmd: "", port: "" }

/** 项目详情页的「站点」卡:自取数,projectId 变化重拉。 */
export function SitesCard({ projectId }: { projectId: number }) {
  const [sites, setSites] = useState<SiteItem[] | null>(null)
  const [err, setErr] = useState("")
  const [msg, setMsg] = useState("")
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)
  const [probing, setProbing] = useState<string | null>(null) // 正在手动探活的站点名

  const load = useCallback(() => {
    fetchSites(projectId)
      .then((s) => {
        setSites(s)
        setErr("")
      })
      .catch((e: Error) => setErr(e.message))
  }, [projectId])
  useEffect(() => { load() }, [load])

  const act = (fn: () => Promise<unknown>, ok: string) => {
    setMsg("")
    setBusy(true)
    fn()
      .then(() => { setMsg(ok); load() })
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setBusy(false))
  }

  /** 手动探活:即时回显存活与否;挂了(探活 ✗)状态灯转红、出「恢复」钮拉起。 */
  const probe = (name: string) => {
    setMsg("")
    setProbing(name)
    probeSite(projectId, name)
      .then((r) => {
        setMsg(r.ok ? `「${name}」存活 ✓` : `「${name}」探活 ✗ —— 已挂,点「恢复」拉起`)
        load()
      })
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setProbing(null))
  }

  const publish = () => {
    const port = form.port.trim() ? parseSitePort(form.port) : null
    if (form.port.trim() && port == null) {
      setMsg(`端口须为 ${4700}-${4799} 段内数字`)
      return
    }
    setMsg("")
    setBusy(true)
    publishSite(projectId, {
      name: form.name.trim(),
      dir: form.dir.trim() || ".",
      cmd: form.cmd.trim(),
      port,
    })
      .then((s) => {
        setMsg(`已发布${s.port != null ? ` :${s.port}` : ""}`)
        setForm(EMPTY_FORM)
        setAdding(false)
        load()
      })
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setBusy(false))
  }

  const hostname = window.location.hostname
  const canPublish = form.name.trim() && form.cmd.trim()

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-medium">
            <Globe className="size-3.5" /> 站点
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            工作区服务发布为临时站点(端口段 {4700}-{4799},每项目最多 3 个)
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button variant="ghost" size="sm" onClick={load} title="刷新">
            <RefreshCw className="size-3.5" />
          </Button>
          <Button variant="outline" size="sm" onClick={() => setAdding((v) => !v)}>
            <Plus className="size-3.5" /> 发布
          </Button>
        </div>
      </div>

      {adding && (
        <div className="mt-2.5 space-y-2">
          <div className="flex flex-wrap gap-2">
            <Input
              className="h-8 w-36 text-xs"
              placeholder="站点名(英文/数字)"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
            <Input
              className="h-8 w-40 text-xs"
              placeholder="目录(相对项目根,默认 .)"
              value={form.dir}
              onChange={(e) => setForm({ ...form, dir: e.target.value })}
            />
            <Input
              className="h-8 w-28 text-xs"
              placeholder="端口(可选)"
              value={form.port}
              onChange={(e) => setForm({ ...form, port: e.target.value })}
            />
          </div>
          <Input
            className="h-8 w-full font-mono text-xs"
            placeholder='启动命令(如 node index.js / python -m http.server 8080)'
            value={form.cmd}
            onChange={(e) => setForm({ ...form, cmd: e.target.value })}
            onKeyDown={(e) => e.key === "Enter" && canPublish && !busy && publish()}
          />
          <div className="flex items-center gap-2">
            <Button size="sm" className="h-8" disabled={!canPublish || busy} onClick={publish}>
              {busy ? "发布中…" : "发布"}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setAdding(false)}>取消</Button>
          </div>
        </div>
      )}

      {err && (
        <p className="mt-2.5 text-xs text-destructive">
          站点列表拉取失败({err})· 端点未上线属预期,可稍后重试
        </p>
      )}

      {sites != null && sites.length === 0 && !adding && (
        <p className="mt-2.5 rounded-lg border border-dashed border-border px-4 py-5 text-center text-xs text-muted-foreground">
          该项目还没有站点;点「发布」把工作区里的服务挂出来
        </p>
      )}

      {sites != null && sites.length > 0 && (
        <div className="mt-2.5 divide-y divide-border">
          {sites.map((s) => {
            const meta = siteStatusMeta(s.status)
            const url = siteUrl(s.port, hostname)
            const resumable = s.status !== "running"
            return (
              <div key={s.id} className="flex items-center gap-2.5 py-2">
                <span
                  className={cn("size-2 shrink-0 rounded-full", meta.dot)}
                  title={`${meta.label} · 探活 ${
                    s.probe_ok == null ? "—" : s.probe_ok ? "✓" : "✗"
                  }`}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline gap-2">
                    <span className="truncate text-sm">{s.name}</span>
                    {url && (
                      <a
                        href={url}
                        target="_blank"
                        rel="noreferrer"
                        className="truncate font-mono text-[11px] text-primary hover:underline"
                      >
                        {url}
                      </a>
                    )}
                  </div>
                  <p className="truncate font-mono text-[11px] text-muted-foreground">
                    {s.dir} · {s.cmd}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {s.status === "running" && (
                    <>
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-7 w-7 px-0"
                        title="探活"
                        disabled={probing != null || busy}
                        onClick={() => probe(s.name)}
                      >
                        <Activity
                          className={cn("size-3.5", probing === s.name && "animate-pulse")}
                        />
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-7 text-xs"
                        disabled={busy}
                        onClick={() => act(() => pauseSite(projectId, s.name), "已暂停,端口保留")}
                      >
                        暂停
                      </Button>
                    </>
                  )}
                  {resumable && s.status !== "registered" && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 text-xs"
                      disabled={busy}
                      onClick={() => act(() => resumeSite(projectId, s.name), "已恢复")}
                    >
                      恢复
                    </Button>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 text-xs text-destructive hover:border-destructive/50"
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm(`删除站点「${s.name}」?进程停止、端口回收,不可恢复`))
                        act(() => deleteSite(projectId, s.name), "已删除")
                    }}
                  >
                    删除
                  </Button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {msg && <p className="mt-2 text-xs text-muted-foreground">{msg}</p>}
    </section>
  )
}
