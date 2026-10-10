import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { getKey, NeedKeyError } from "@/lib/api"
import { Archive, RefreshCw } from "lucide-react"

/** 设置页:skill 资产一键备份(~/.claude/skills → OSS 私有对象,排除密钥)。 */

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
  url?: string
  ok?: boolean
}

export function SkillBackupCard() {
  const [rec, setRec] = useState<Rec | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")

  const load = useCallback(() => {
    req<Rec>("api/skills/backup")
      .then(setRec)
      .catch((e: Error) => setMsg(e.message))
  }, [])
  useEffect(load, [load])

  const run = async () => {
    setBusy(true)
    setMsg("打包上传中…(秒级)")
    try {
      const r = await req<Rec>("api/skills/backup", { method: "POST" })
      setRec(r)
      setMsg(`已备份:${r.size_kb} KB,用时 ${r.cost_sec}s`)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "备份失败")
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-sm font-medium">
            <Archive className="size-4 text-primary" strokeWidth={1.75} />
            技能资产备份
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {rec?.time
              ? `上次 ${rec.time} · ${rec.size_kb} KB(私链 180 天)`
              : "从未备份——one-take/oss-share 等生产线资产,一键入 OSS 防失传"}
          </p>
        </div>
        <Button variant="outline" size="sm" className="h-7 text-xs" disabled={busy} onClick={() => void run()}>
          {busy ? <RefreshCw className="size-3 animate-spin" strokeWidth={2} /> : null}
          立即备份
        </Button>
      </div>
      <p className="mt-2 text-[10.5px] text-muted-foreground/70">
        打包自动排除 .env 密钥与 __pycache__;恢复:下载对象 tar 解回 ~/.claude/skills
      </p>
      {msg && <p className="mt-1.5 break-all text-xs text-muted-foreground">{msg}</p>}
    </section>
  )
}
