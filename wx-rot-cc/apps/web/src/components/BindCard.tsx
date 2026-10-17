import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { startLogin } from "@/lib/api"

/** 微信绑定卡:未绑定时出码扫码,扫码完成(状态转 running)自动消失。 */
export function BindCard({ state, onChange }: { state: string; onChange: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [tick, setTick] = useState(0)

  // 等待扫码期间轮换二维码(码过期后端会换新 URL,加时间戳防缓存)
  useEffect(() => {
    if (state !== "login_wait" && state !== "login_scanned") return
    const timer = setInterval(() => setTick((v) => v + 1), 3000)
    return () => clearInterval(timer)
  }, [state])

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
      onChange()
    }
  }

  const waiting = state === "login_wait" || state === "login_scanned"

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">绑定微信</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col items-center gap-3">
        {waiting ? (
          <>
            <img
              src={`/api/login/qrcode.svg?t=${tick}`}
              alt="登录二维码"
              className="size-56 rounded-lg border"
            />
            <p className="text-sm text-muted-foreground">
              {state === "login_scanned" ? "已扫码,确认中…" : "用要当机器人的微信号扫码"}
            </p>
          </>
        ) : (
          <>
            <p className="text-sm text-muted-foreground">
              {state === "error" ? "出错了,可重新生成二维码" : "机器人微信未绑定"}
            </p>
            <Button onClick={start} disabled={busy}>
              {busy ? "生成中…" : "生成二维码"}
            </Button>
          </>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  )
}
