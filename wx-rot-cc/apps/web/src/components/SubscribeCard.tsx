import { useCallback, useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import {
  createSubscribe,
  fetchBotQrcode,
  fetchSubscriptions,
  NeedKeyError,
  saveBotQrcode,
  type Subscription,
} from "@/lib/api"
import { cn } from "@/lib/utils"

/** 订阅推送:生成邀请口令 + 订阅列表 + 机器人二维码配置。10s 自动刷新。 */
export function SubscribeCard() {
  const [subs, setSubs] = useState<Subscription[]>([])
  const [qrUrl, setQrUrl] = useState("")
  const [qrDraft, setQrDraft] = useState("")
  const [msg, setMsg] = useState("")
  const [needKey, setNeedKey] = useState(false)

  const load = useCallback(() => {
    fetchSubscriptions()
      .then(setSubs)
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [])

  useEffect(() => {
    load()
    fetchBotQrcode()
      .then((v) => {
        setQrUrl(v)
        setQrDraft(v)
      })
      .catch(() => {})
    const timer = setInterval(load, 10000)
    return () => clearInterval(timer)
  }, [load])

  if (needKey) return null

  async function create() {
    try {
      const r = await createSubscribe()
      setMsg(`邀请 ${r.code} 已生成,链接已复制:${r.url}`)
      await navigator.clipboard.writeText(r.url).catch(() => {})
      load()
    } catch {
      setMsg("生成失败,请重试")
    }
  }

  async function saveQr() {
    try {
      await saveBotQrcode(qrDraft.trim())
      setQrUrl(qrDraft.trim())
      setMsg("二维码已更新")
    } catch {
      setMsg("保存失败,请重试")
    }
  }

  const active = subs.filter((s) => s.state === "active").length

  return (
    <Card>
      <CardContent className="space-y-3 pt-4">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium">订阅推送</span>
          <span className="text-xs text-muted-foreground">
            已开通 {active} / 邀请 {subs.length}
          </span>
        </div>

        <div className="flex gap-2">
          <Button size="sm" onClick={create}>
            生成邀请
          </Button>
          {msg && <p className="truncate text-xs text-muted-foreground self-center">{msg}</p>}
        </div>

        <div className="flex gap-2">
          <Input
            placeholder="机器人二维码图片 URL(订阅页展示用)"
            value={qrDraft}
            onChange={(e) => setQrDraft(e.target.value)}
            className="text-xs"
          />
          <Button size="sm" variant="outline" onClick={saveQr} disabled={qrDraft.trim() === qrUrl}>
            保存
          </Button>
        </div>

        <div className="divide-y rounded-md border">
          {subs.length === 0 && (
            <p className="p-3 text-xs text-muted-foreground">
              还没有邀请。生成后把订阅链接发给对方:扫码加好友 → 发口令即开通。
            </p>
          )}
          {subs.map((s) => (
            <div key={s.code} className="flex items-center gap-3 px-3 py-2 text-sm">
              <code className="font-mono font-bold tracking-widest">{s.code}</code>
              <span
                className={cn(
                  "rounded px-1.5 py-0.5 text-[10px]",
                  s.state === "active" ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground"
                )}
              >
                {s.state === "active" ? "已开通" : "待发送"}
              </span>
              <span className="ml-auto truncate text-xs text-muted-foreground">
                {s.state === "active" ? s.display_name || s.sender?.slice(0, 16) : "—"}
              </span>
              <Button
                size="sm"
                variant="ghost"
                className="h-6 px-2 text-xs"
                onClick={() =>
                  navigator.clipboard
                    .writeText(`${location.origin}/s/${s.code}`)
                    .then(() => setMsg(`订阅链接已复制:/s/${s.code}`))
                    .catch(() => {})
                }
              >
                复制链接
              </Button>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}
