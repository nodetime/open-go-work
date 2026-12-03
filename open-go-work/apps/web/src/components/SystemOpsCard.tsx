/** 系统运维卡(设置·运行环境):一键体检(只读)与一键重启(服务/网关)。
 *
 * 重启服务的红线在服务端(systemd-run 独立 unit + 45s 延迟,绝不自杀),
 * 前端只负责:确认弹窗 → 调用 → 重启中状态轮询 /health 恢复后提示刷新。 */
import { useCallback, useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { RotateCw, ShieldCheck } from "lucide-react"

interface DoctorItem {
  name: string
  ok: boolean
  detail: string
}

type RestartKind = "app" | "gateway" | "both"

export function SystemOpsCard() {
  const [items, setItems] = useState<DoctorItem[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")
  const [restarting, setRestarting] = useState<RestartKind | null>(null)
  const pollRef = useRef<number | null>(null)

  useEffect(() => () => {
    if (pollRef.current) window.clearInterval(pollRef.current)
  }, [])

  const doctor = useCallback(async () => {
    setBusy(true)
    setMsg("")
    try {
      const r = await fetch("/api/system/doctor", {
        headers: { "X-Admin-Key": localStorage.getItem("open-go-work_key") || "" },
      })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const d = (await r.json()) as { items: DoctorItem[] }
      setItems(d.items)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "体检失败")
    } finally {
      setBusy(false)
    }
  }, [])

  /** 重启:确认 → 调用;app 重启有 45s 延迟,期间轮询 /health,恢复即提示。 */
  const restart = useCallback(
    (kind: RestartKind) => {
      const label = kind === "both" ? "服务和网关" : kind === "app" ? "服务" : "网关"
      const warn =
        kind === "gateway"
          ? "重启网关会断掉进行中的模型请求,在途任务会失败。"
          : "重启服务会打断在途任务(约 30~60 秒不可用)。"
      if (!window.confirm(`确定重启${label}?${warn}`)) return
      setBusy(true)
      setMsg("")
      setRestarting(kind)
      fetch("/api/system/restart", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Key": localStorage.getItem("open-go-work_key") || "",
        },
        body: JSON.stringify({
          targets: kind === "both" ? ["app", "gateway"] : [kind],
        }),
      })
        .then(async (r) => {
          if (r.status === 409) {
            const d = (await r.json()) as { detail?: string }
            setMsg(d.detail || "有任务在跑")
            setRestarting(null)
            return
          }
          if (!r.ok) throw new Error(`HTTP ${r.status}`)
          setMsg(`已排定重启${label},约 45 秒后生效…`)
          if (kind !== "gateway") {
            // 服务要重启:轮询探活,回来了提示刷新(前端包带 hash,普通刷新即新)
            if (pollRef.current) window.clearInterval(pollRef.current)
            pollRef.current = window.setInterval(() => {
              fetch("/health")
                .then((h) => {
                  if (h.ok) {
                    if (pollRef.current) window.clearInterval(pollRef.current)
                    pollRef.current = null
                    setRestarting(null)
                    setBusy(false)
                    setMsg("重启完成,刷新页面即可回到最新版")
                  }
                })
                .catch(() => {})
            }, 3000)
          } else {
            setRestarting(null)
            setBusy(false)
            setMsg(`网关已重启`)
          }
        })
        .catch((e: unknown) => {
          setMsg(e instanceof Error ? e.message : "重启请求失败")
          setRestarting(null)
          setBusy(false)
        })
    },
    [],
  )

  const bad = items?.filter((i) => !i.ok).length ?? 0

  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="text-sm font-medium">系统体检与重启</div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {restarting
              ? "重启中…服务回来后这里会自动提示"
              : "体检只读零副作用;重启服务走独立单元延迟执行,不打断自检"}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => void doctor()}
        >
          <ShieldCheck className="size-3.5" /> {busy ? "检查中…" : "一键体检"}
        </Button>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => restart("app")}
        >
          <RotateCw className="size-3.5" /> 重启服务
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => restart("gateway")}
        >
          <RotateCw className="size-3.5" /> 重启网关
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => restart("both")}
        >
          <RotateCw className="size-3.5" /> 全部重启
        </Button>
      </div>

      {msg && <p className="mt-2 text-xs text-muted-foreground">{msg}</p>}

      {items && (
        <div className="mt-3 border-t border-dashed border-border pt-3">
          <p className="text-xs text-muted-foreground">
            {bad === 0 ? "全部通过 ✅" : `${bad} 项未过 ❌`}
          </p>
          <ul className="mt-1.5 space-y-1">
            {items.map((i) => (
              <li key={i.name} className="flex items-baseline gap-2 text-xs">
                <span
                  className={cn(
                    "inline-block size-1.5 shrink-0 rounded-full",
                    i.ok ? "bg-primary" : "bg-destructive",
                  )}
                />
                <span className="shrink-0">{i.name}</span>
                <span
                  className={cn(
                    "min-w-0 truncate",
                    i.ok ? "text-muted-foreground/70" : "text-destructive",
                  )}
                  title={i.detail}
                >
                  {i.detail}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
