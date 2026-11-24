import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { getKey, NeedKeyError } from "@/lib/api"
import { cn } from "@/lib/utils"
import { KeyRound, Pencil, RefreshCw, ShieldCheck } from "lucide-react"

/** 设置页 · 配置(定义时)首卡:凭证配置中心(ADR-005)。
 * 三件凭证:测活(绿/红/黄三态)+ 粘贴即换;值只进不出(掩码展示)。 */

interface Cred {
  name: string
  label: string
  masked: string
}

type ProbeState = "ok" | "invalid" | "blocked" | "unset"

interface ProbeResult {
  state: ProbeState
  detail: string
}

const STATE_STYLE: Record<ProbeState, { dot: string; text: string; label: string }> = {
  ok: { dot: "bg-emerald-500", text: "text-emerald-600 dark:text-emerald-400", label: "有效" },
  invalid: { dot: "bg-red-500", text: "text-red-600 dark:text-red-400", label: "失效" },
  blocked: { dot: "bg-amber-500", text: "text-amber-600 dark:text-amber-400", label: "受限" },
  unset: { dot: "bg-muted-foreground/30", text: "text-muted-foreground", label: "未配置" },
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
      /* 退状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

export function CredsCard() {
  const [creds, setCreds] = useState<Cred[]>([])
  const [probes, setProbes] = useState<Record<string, ProbeResult>>({})
  const [testing, setTesting] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState("")
  const [msg, setMsg] = useState("")

  const load = useCallback(() => {
    req<{ creds: Cred[] }>("/api/creds")
      .then((r) => setCreds(r.creds))
      .catch((e: Error) => setMsg(e.message))
  }, [])
  useEffect(load, [load])

  const test = async (name: string) => {
    setTesting(name)
    setMsg("")
    try {
      const r = await req<ProbeResult>(`/api/creds/${name}/test`, { method: "POST" })
      setProbes((p) => ({ ...p, [name]: r }))
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "测活失败")
    } finally {
      setTesting(null)
    }
  }

  const save = async (name: string) => {
    setMsg("")
    try {
      const r = await req<{ ok: boolean; msg: string }>(`/api/creds/${name}`, {
        method: "POST",
        body: JSON.stringify({ value: draft }),
      })
      setMsg(r.msg)
      setEditing(null)
      setDraft("")
      load()
      setProbes((p) => ({ ...p, [name]: { state: "unset", detail: "已更新,建议测活" } }))
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存失败")
    }
  }

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center gap-2">
        <KeyRound className="size-4 text-primary" strokeWidth={1.75} />
        <div className="text-sm font-medium">凭证配置中心</div>
        <span className="text-[11px] text-muted-foreground">配置(定义时)· 值只进不出</span>
      </div>
      <ul className="mt-3 space-y-2.5">
        {creds.map((c) => {
          const st = STATE_STYLE[probes[c.name]?.state ?? (c.masked ? "unset" : "unset")]
          return (
            <li key={c.name} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="w-32 shrink-0 text-muted-foreground">{c.label}</span>
              <span className="inline-block size-2 shrink-0 rounded-full" />
              <span className={cn("font-mono text-[11px]", c.masked ? "text-foreground/75" : "text-muted-foreground/50")}>
                {c.masked || "(未配置)"}
              </span>
              {probes[c.name] && (
                <span className={cn("flex items-center gap-1", st.text)}>
                  <span className={cn("inline-block size-1.5 rounded-full", st.dot)} />
                  {st.label}
                  <span className="text-muted-foreground/70">· {probes[c.name].detail}</span>
                </span>
              )}
              <span className="ml-auto flex items-center gap-1">
                <Button variant="outline" size="sm" className="h-6 px-2 text-[11px]"
                  disabled={testing === c.name || !c.masked}
                  onClick={() => void test(c.name)}>
                  {testing === c.name ? (
                    <RefreshCw className="size-3 animate-spin" strokeWidth={2} />
                  ) : (
                    <ShieldCheck className="size-3" strokeWidth={1.75} />
                  )}
                  测活
                </Button>
                <Button variant="ghost" size="sm" className="h-6 px-2 text-[11px]"
                  onClick={() => { setEditing(editing === c.name ? null : c.name); setDraft("") }}>
                  <Pencil className="size-3" strokeWidth={1.75} />
                  {editing === c.name ? "收起" : "更换"}
                </Button>
              </span>
              {editing === c.name && (
                <div className="flex w-full items-center gap-1.5 pl-34">
                  <input
                    type="password"
                    className="h-7 flex-1 rounded-md border border-input bg-card px-2 text-xs outline-none focus:border-primary/50"
                    placeholder={c.name === "oss_ak" ? "新 AK(保存后需再换 Secret)" : "粘贴新值…"}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                  />
                  <Button size="sm" className="h-7 px-3 text-[11px]" disabled={!draft.trim()} onClick={() => void save(c.name)}>
                    保存
                  </Button>
                </div>
              )}
            </li>
          )
        })}
        {!creds.length && <li className="text-xs text-muted-foreground">加载中…</li>}
      </ul>
      <p className="mt-2 text-[10.5px] leading-relaxed text-muted-foreground/70">
        智谱更换后同步 server .env,重启生效;OSS AK/Secret 成对保存后透写 oss-share;
        知乎 z_c0 已自动接管旧 cookie 文件。「受限」= 网络风控,凭证未必失效。
      </p>
      {msg && <p className="mt-1.5 text-xs text-muted-foreground">{msg}</p>}
    </section>
  )
}
