import { useCallback, useEffect, useState } from "react"
import { BindCard } from "@/components/BindCard"
import { Button } from "@/components/ui/button"
import { KeyGate } from "@/components/KeyGate"
import { MessageList } from "@/components/MessageList"
import { StatusCard } from "@/components/StatusCard"
import { SubscribeCard } from "@/components/SubscribeCard"
import {
  fetchMessages,
  fetchStatus,
  getKey,
  logout,
  NeedKeyError,
  type MessageRecord,
  type StatusResponse,
} from "@/lib/api"

/** 管理台:状态卡 + 双向消息流水,5s 自动刷新。 */
export function AdminPage() {
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [records, setRecords] = useState<MessageRecord[]>([])
  const [needKey, setNeedKey] = useState(false)
  const [direction, setDirection] = useState("")

  const load = useCallback(() => {
    Promise.all([
      fetchStatus(),
      fetchMessages(direction || undefined),
    ])
      .then(([s, m]) => {
        setStatus(s)
        setRecords(m)
        setNeedKey(false)
      })
      .catch((e: unknown) => {
        if (e instanceof NeedKeyError) setNeedKey(true)
      })
  }, [direction])

  useEffect(() => {
    load()
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [load])

  if (needKey && !getKey()) {
    return (
      <div className="min-h-dvh p-4">
        <KeyGate onSaved={load} />
      </div>
    )
  }

  async function rebind() {
    if (!confirm("解绑当前微信号并清空会话?解绑后需重新扫码登录。")) return
    try {
      const r = await logout()
      alert(r.msg + (r.ok ? "\n然后访问 /login 扫码" : ""))
      load()
    } catch {
      setNeedKey(true)
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-4 pb-16">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-bold">wx-rot-cc 管理台</h1>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground">每 5s 自动刷新</span>
          <Button variant="outline" size="sm" onClick={rebind}>
            换绑微信
          </Button>
        </div>
      </header>
      <StatusCard status={status} />
      {status && status.state !== "running" && (
        <BindCard state={status.state} onChange={load} />
      )}
      <SubscribeCard />
      <MessageList
        records={records}
        direction={direction}
        onDirectionChange={setDirection}
        onRenamed={load}
      />
    </div>
  )
}
