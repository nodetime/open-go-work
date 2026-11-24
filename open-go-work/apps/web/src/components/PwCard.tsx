import { useCallback, useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { getKey, NeedKeyError } from "@/lib/api"
import { cn } from "@/lib/utils"
import { Download, Monitor, MonitorOff, RefreshCw, Trash2 } from "lucide-react"

/** 设置页:浏览器自动化(Playwright)运行时管理——库版本/浏览器缓存/有头无头。 */

interface PwBrowser {
  name: string
  family: string
  revisions: string[]
  size_mb: number
}

interface PwDep {
  name: string
  label: string
  kind: "pip" | "system"
  ok: boolean
  hint: string
}

interface PwStatus {
  current: string
  lib_versions: string[]
  browsers: PwBrowser[]
  headless: boolean
  deps: PwDep[]
  busy: boolean
  last: { op: string; ok: boolean; detail: string } | null
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", "X-Admin-Key": getKey() },
  })
  if (res.status === 401) throw new NeedKeyError()
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* 无 body 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

const pwStatus = () => req<PwStatus>("/api/pw/status")
const pwInstall = (body: object) =>
  req<{ ok: boolean; msg: string }>("/api/pw/install", {
    method: "POST",
    body: JSON.stringify(body),
  })
const pwUninstall = (name: string, revision: string) =>
  req<{ ok: boolean }>("/api/pw/uninstall", {
    method: "POST",
    body: JSON.stringify({ name, revision }),
  })
const pwHeadless = (headless: boolean) =>
  req<{ ok: boolean }>("/api/pw/headless", {
    method: "POST",
    body: JSON.stringify({ headless }),
  })
const pwStale = () => req<{ stale: { name: string; revision: string; size_mb: number }[] }>("/api/pw/stale")
const pwCleanStale = () =>
  req<{ removed: number; detail: string }>("/api/pw/clean-stale", { method: "POST" })
const pwInstallDeps = (names: string[]) =>
  req<{ ok: boolean; msg: string }>("/api/pw/install-deps", {
    method: "POST",
    body: JSON.stringify({ names }),
  })

export function PwCard() {
  const [st, setSt] = useState<PwStatus | null>(null)
  const [stale, setStale] = useState<{ name: string; revision: string; size_mb: number }[]>([])
  const [pick, setPick] = useState("")
  const [msg, setMsg] = useState("")
  const timer = useRef<number | null>(null)

  const load = useCallback(() => {
    pwStatus()
      .then((s) => {
        setSt(s)
        if (!s.busy && timer.current) {
          window.clearInterval(timer.current)
          timer.current = null
        }
      })
      .catch((e: Error) => setMsg(e.message))
    pwStale()
      .then((r) => setStale(r.stale))
      .catch(() => {})
  }, [])

  useEffect(() => {
    load()
    return () => {
      if (timer.current) window.clearInterval(timer.current)
    }
  }, [load])

  const poll = () => {
    if (!timer.current) timer.current = window.setInterval(load, 3000)
  }

  const act = (body: object, label: string) => {
    setMsg(`${label} 已发起…`)
    pwInstall(body)
      .then((r) => {
        setMsg(r.msg)
        load()
        poll()
      })
      .catch((e: Error) => setMsg(e.message))
  }

  const del = async (name: string, revision: string) => {
    if (!window.confirm(`删除浏览器缓存 ${name}-${revision}?磁盘空间随之释放。`)) return
    try {
      await pwUninstall(name, revision)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "删除失败")
    }
  }

  const toggleHeadless = async (v: boolean) => {
    if (!v && !window.confirm("切到有头模式?服务器无显示器,技能脚本需要有 xvfb 才能真跑有头,继续?"))
      return
    try {
      await pwHeadless(v)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "设置失败")
    }
  }

  const latest = st?.lib_versions?.[0]

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="text-sm font-medium">浏览器自动化 · Playwright</div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            演示视频/截图技能的运行时;库 {st?.current || "未装"}
            {latest && latest !== st?.current && (
              <span className="text-amber-600 dark:text-amber-400">(最新 {latest})</span>
            )}
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs"
            disabled={!!st?.busy}
            onClick={() => act({ kind: "lib", version: "" }, "升级库")}
          >
            <Arrow />
            升级库
          </Button>
        </div>
      </div>

      {/* 库版本下拉装指定版 */}
      <div className="mt-3 flex items-center gap-2 text-xs">
        <select
          className="h-7 rounded-md border border-input bg-card px-1.5 text-xs"
          value={pick}
          onChange={(e) => setPick(e.target.value)}
        >
          <option value="">装指定版本…</option>
          {st?.lib_versions?.map((v) => (
            <option key={v} value={v}>{v}</option>
          ))}
        </select>
        <Button
          variant="outline"
          size="sm"
          className="h-7 text-xs"
          disabled={!pick || !!st?.busy}
          onClick={() => {
            act({ kind: "lib", version: pick }, `装库 ${pick}`)
            setPick("")
          }}
        >
          安装
        </Button>
      </div>

      {/* 升级残留:已装但当前库不再引用(一键清,当前引用绝不动) */}
      {stale.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-amber-500/40 bg-amber-500/5 px-2 py-1.5 text-[11px]">
          <span className="text-amber-600 dark:text-amber-400">
            升级残留 {stale.length} 项({Math.round(stale.reduce((a, x) => a + x.size_mb, 0))} MB)
          </span>
          <span className="truncate font-mono text-[10px] text-muted-foreground/60">
            {stale.map((x) => `${x.name}-${x.revision}`).join(" · ")}
          </span>
          <Button
            variant="outline"
            size="sm"
            className="ml-auto h-6 px-2 text-[11px]"
            disabled={!!st?.busy}
            onClick={() => {
              if (!window.confirm(`清理 ${stale.length} 项升级残留(约 ${Math.round(stale.reduce((a, x) => a + x.size_mb, 0))} MB)?当前在用的不受影响。`))
                return
              pwCleanStale()
                .then((r) => {
                  setMsg(`已清理:${r.detail}`)
                  setStale([])
                })
                .catch((e: Error) => setMsg(e.message))
            }}
          >
            清理残留
          </Button>
        </div>
      )}

      {/* 浏览器缓存 */}
      <div className="mt-3 border-t border-dashed border-border pt-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-muted-foreground">浏览器:</span>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs"
            disabled={!!st?.busy}
            onClick={() => act({ kind: "browser", browser: "chromium", with_deps: false }, "装 chromium")}
          >
            <Download className="size-3" strokeWidth={1.75} />
            chromium(含 headless 壳)
          </Button>
        </div>
        {st?.browsers?.length ? (
          <ul className="mt-2 space-y-1">
            {st.browsers.map((b) =>
              b.revisions.map((rev) => (
                <li
                  key={`${b.name}-${rev}`}
                  className="flex items-center gap-2 text-[11px] text-muted-foreground"
                >
                  <span className="font-mono text-foreground/75">{b.name}-{rev}</span>
                  <span className="tabular-nums">{b.size_mb} MB</span>
                  <button
                    className="ml-auto rounded p-0.5 opacity-50 transition-opacity hover:opacity-100 hover:text-destructive"
                    title="删缓存"
                    onClick={() => void del(b.name, rev)}
                  >
                    <Trash2 className="size-3" strokeWidth={1.75} />
                  </button>
                </li>
              )),
            )}
          </ul>
        ) : (
          <p className="mt-2 text-[11px] text-muted-foreground/70">
            还没装浏览器,点上面按钮下载(chromium 为演示视频默认件)
          </p>
        )}
      </div>

      {/* 有头/无头 */}
      <div className="mt-3 flex items-center justify-between border-t border-dashed border-border pt-3">
        <div className="flex items-center gap-2 text-xs">
          {st?.headless ? (
            <MonitorOff className="size-4 text-muted-foreground" strokeWidth={1.75} />
          ) : (
            <Monitor className="size-4 text-primary" strokeWidth={1.75} />
          )}
          <span className="text-muted-foreground">
            {st?.headless ? "无头模式(服务器默认)" : "有头模式(需 xvfb)"}
          </span>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-7 text-xs"
          onClick={() => void toggleHeadless(!st?.headless)}
        >
          切换
        </Button>
      </div>

      {/* one-take 技能依赖体检 */}
      {st?.deps?.length ? (
        <div className="mt-3 border-t border-dashed border-border pt-3">
          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground">
              演示视频技能依赖(one-take)
            </span>
            {st.deps.some((d) => !d.ok) && (
              <Button
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                disabled={!!st?.busy}
                onClick={() => {
                  setMsg("依赖补齐已发起…")
                  pwInstallDeps(st.deps.filter((d) => !d.ok).map((d) => d.name))
                    .then((r) => {
                      setMsg(r.msg)
                      load()
                      poll()
                    })
                    .catch((e: Error) => setMsg(e.message))
                }}
              >
                一键补齐缺项
              </Button>
            )}
          </div>
          <ul className="mt-1.5 space-y-0.5">
            {st.deps.map((d) => (
              <li key={d.name} className="flex items-center gap-2 text-[11px]">
                <span className={d.ok ? "text-emerald-600 dark:text-emerald-400" : "text-destructive"}>
                  {d.ok ? "✓" : "✗"}
                </span>
                <span className="text-muted-foreground">{d.label}</span>
                {!d.ok && d.hint && (
                  <span className="ml-auto font-mono text-[10px] text-muted-foreground/60">{d.hint}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {st?.busy && (
        <p className="mt-3 flex items-center gap-1.5 text-xs text-primary">
          <RefreshCw className="size-3.5 animate-spin" strokeWidth={2} />
          安装进行中(分钟级网络动作),自动轮询…
        </p>
      )}
      {msg && <p className="mt-2 break-all text-xs text-muted-foreground">{msg}</p>}
      {st?.last && (
        <pre
          className={cn(
            "mt-2 max-h-28 overflow-y-auto rounded-md border border-border bg-muted/30 p-2 font-mono text-[10px] leading-relaxed",
            st.last.ok ? "text-muted-foreground" : "text-destructive",
          )}
        >
          {st.last.detail || "(无输出)"}
        </pre>
      )}
    </section>
  )
}

function Arrow() {
  return <RefreshCw className="size-3" strokeWidth={1.75} />
}
