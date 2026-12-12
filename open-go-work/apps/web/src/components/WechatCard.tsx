/** 微信通道卡(IM 页):在线状态、解绑重登;未绑定时标题行只给一个「绑定微信」按钮,
 *  点「绑定微信」后才展开二维码——不再用整块「绑定微信」卡占位。桌面手机共用一份响应式布局。 */
import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { startLogin, type StatusResponse } from "@/lib/api"
import { rebind, wechatCaption } from "@/pages/settings/shared"

const QR_REFRESH_MS = 3000

export function WechatCard({ status, onChanged }: { status: StatusResponse | null; onChanged: () => void }) {
  const state = status?.state ?? ""
  const running = state === "running"
  const waiting = state === "login_wait" || state === "login_scanned"
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [tick, setTick] = useState(0)

  // 等待扫码期间轮换二维码(码过期后端会换新 URL,加时间戳防缓存)
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(() => setTick((v) => v + 1), QR_REFRESH_MS)
    return () => clearInterval(timer)
  }, [waiting])

  async function start() {
    setBusy(true)
    setError("")
    try {
      const r = await startLogin()
      if (!r.ok) setError(r.msg)
    } catch (e) {
      setError(e instanceof Error ? e.message : "启动失败")
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const caption = state === "error" ? "出错了,可重新绑定" : wechatCaption(running)

  return (
    <section className="rounded-lg border border-border bg-card p-4" aria-label="微信通道">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-medium">微信</div>
          <p className="mt-0.5 text-xs text-muted-foreground">{caption}</p>
        </div>
        {running && (
          <Button variant="outline" size="sm" onClick={() => rebind(onChanged)} disabled={!status}>
            解绑重登
          </Button>
        )}
        {status && !running && !waiting && (
          <Button size="sm" onClick={() => void start()} disabled={busy}>
            {busy ? "生成中…" : "绑定微信"}
          </Button>
        )}
      </div>
      {waiting && (
        <div className="mt-3 flex flex-col items-center gap-2 border-t border-dashed border-border pt-3">
          <img
            src={`/api/login/qrcode.svg?t=${tick}`}
            alt="登录二维码"
            className="size-44 rounded-md border border-border bg-white p-1.5"
          />
          <p className="text-xs text-muted-foreground">
            {state === "login_scanned" ? "已扫码,确认中…" : "用要当机器人的微信号扫码"}
          </p>
        </div>
      )}
      {error && <p className="mt-2 text-xs text-destructive">{error}</p>}
    </section>
  )
}
