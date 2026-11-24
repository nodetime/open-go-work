import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { getKey, NeedKeyError } from "@/lib/api"
import { cn } from "@/lib/utils"
import { Archive, ChevronDown, RefreshCw } from "lucide-react"

/** 设置页:skill 资产备份闭环——备份(排除密钥)+ 详情 manifest + 比对式恢复
 * (backup_only/differs 勾选恢复,被覆盖原件先快照;local_only 不动)。 */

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

interface Rec {
  time?: string
  size_kb?: number
  cost_sec?: number
  manifest?: { name: string; files: number; size_bytes: number }[]
}

interface PlanItem {
  path: string
  status: "backup_only" | "differs" | "same" | "local_only"
  size: number
}

const STATUS_UI: Record<PlanItem["status"], { text: string; cls: string; pick: boolean }> = {
  backup_only: { text: "备份独有", cls: "text-amber-600 dark:text-amber-400", pick: true },
  differs: { text: "内容不同", cls: "text-red-600 dark:text-red-400", pick: true },
  same: { text: "一致", cls: "text-muted-foreground", pick: false },
  local_only: { text: "本地独有(不动)", cls: "text-emerald-600 dark:text-emerald-400", pick: false },
}

export function SkillBackupCard() {
  const [rec, setRec] = useState<Rec | null>(null)
  const [busy, setBusy] = useState("")
  const [msg, setMsg] = useState("")
  const [detail, setDetail] = useState(false)
  const [plan, setPlan] = useState<PlanItem[] | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())

  const load = useCallback(() => {
    req<Rec>("/api/skills/backup")
      .then(setRec)
      .catch((e: Error) => setMsg(e.message))
  }, [])
  useEffect(load, [load])

  const run = async () => {
    setBusy("backup")
    setMsg("打包上传中…(秒级)")
    try {
      const r = await req<Rec>("/api/skills/backup", { method: "POST" })
      setMsg(`已备份:${r.size_kb} KB,用时 ${r.cost_sec}s`)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "备份失败")
    } finally {
      setBusy("")
    }
  }

  const makePlan = async () => {
    setBusy("plan")
    setMsg("拉取备份并比对…")
    try {
      const r = await req<{ items: PlanItem[] }>("/api/skills/restore-plan", { method: "POST" })
      setPlan(r.items)
      setPicked(new Set(r.items.filter((i) => STATUS_UI[i.status].pick).map((i) => i.path)))
      setMsg(`比对完成:${r.items.length} 项`)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "比对失败")
    } finally {
      setBusy("")
    }
  }

  const restore = async () => {
    if (!window.confirm(`恢复选中的 ${picked.size} 个文件?被覆盖的本地原件会先快照。`)) return
    setBusy("restore")
    setMsg("恢复中…")
    try {
      const r = await req<{ restored: number }>("/api/skills/restore", {
        method: "POST",
        body: JSON.stringify({ paths: [...picked] }),
      })
      setMsg(`已恢复 ${r.restored} 个文件(原件快照在 restore-snapshots/)`)
      setPlan(null)
      load()
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "恢复失败")
    } finally {
      setBusy("")
    }
  }

  const kb = (b?: number) => (b == null ? "" : `${Math.round(b / 1024)} KB`)

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-sm font-medium">
            <Archive className="size-4 text-primary" strokeWidth={1.75} />
            技能资产备份
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {rec?.time ? `上次 ${rec.time} · ${rec.size_kb} KB` : "从未备份"}
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          <Button variant="outline" size="sm" className="h-7 text-xs" disabled={!!busy} onClick={() => void run()}>
            {busy === "backup" ? <RefreshCw className="size-3 animate-spin" strokeWidth={2} /> : null}
            立即备份
          </Button>
          {rec?.time && (
            <Button variant="outline" size="sm" className="h-7 text-xs" disabled={!!busy} onClick={() => void makePlan()}>
              {busy === "plan" ? <RefreshCw className="size-3 animate-spin" strokeWidth={2} /> : null}
              比对恢复
            </Button>
          )}
        </div>
      </div>

      {rec?.manifest?.length ? (
        <div className="mt-2 border-t border-dashed border-border pt-2">
          <button className="flex items-center gap-1 text-xs text-muted-foreground" onClick={() => setDetail(!detail)}>
            <ChevronDown className={cn("size-3 transition-transform", detail && "rotate-180")} strokeWidth={2} />
            包内明细({rec.manifest.length} 个技能)
          </button>
          {detail && (
            <table className="mt-1.5 w-full text-[11px]">
              <tbody>
                {rec.manifest.map((m) => (
                  <tr key={m.name} className="border-b border-border/50 last:border-0">
                    <td className="py-0.5 font-mono">{m.name}</td>
                    <td className="py-0.5 text-right tabular-nums text-muted-foreground">{m.files} 文件</td>
                    <td className="py-0.5 text-right tabular-nums text-muted-foreground">{kb(m.size_bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : null}

      {plan && (
        <div className="mt-2 max-h-64 overflow-y-auto rounded-md border border-border p-2">
          <div className="mb-1.5 flex items-center justify-between">
            <span className="text-xs font-medium">比对结果(勾选要恢复的)</span>
            <Button size="sm" className="h-6 px-2 text-[11px]" disabled={!picked.size || !!busy} onClick={() => void restore()}>
              {busy === "restore" ? <RefreshCw className="size-3 animate-spin" strokeWidth={2} /> : null}
              恢复选中 {picked.size}
            </Button>
          </div>
          {plan.map((it) => (
            <label key={it.path} className="flex items-center gap-2 py-0.5 text-[11px]">
              <input
                type="checkbox"
                className="size-3"
                disabled={!STATUS_UI[it.status].pick}
                checked={picked.has(it.path)}
                onChange={(e) => {
                  const n = new Set(picked)
                  if (e.target.checked) n.add(it.path)
                  else n.delete(it.path)
                  setPicked(n)
                }}
              />
              <span className="min-w-0 flex-1 truncate font-mono">{it.path}</span>
              <span className={STATUS_UI[it.status].cls}>{STATUS_UI[it.status].text}</span>
            </label>
          ))}
        </div>
      )}

      {msg && <p className="mt-1.5 break-all text-xs text-muted-foreground">{msg}</p>}
    </section>
  )
}
