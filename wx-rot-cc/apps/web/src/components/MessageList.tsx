import { useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { MessageRecord } from "@/lib/api"
import { renameContact } from "@/lib/api"
import { cn } from "@/lib/utils"

function DirectionBadge({ direction }: { direction: "in" | "out" }) {
  return direction === "in" ? (
    <Badge className="bg-primary/15 text-primary hover:bg-primary/15">⇙ 入站</Badge>
  ) : (
    <Badge variant="secondary">⇗ 出站</Badge>
  )
}

function RecordCard({ m, onRename }: { m: MessageRecord; onRename?: () => void }) {
  const [open, setOpen] = useState(false)
  const failed = m.status === "failed"
  const who = m.sender_name || m.sender

  async function rename() {
    const name = prompt("备注名(留空删除):", m.sender_name || "")
    if (name === null) return
    await renameContact(m.sender, name.trim())
    onRename?.()
  }

  return (
    <Card
      className="cursor-pointer py-2 transition-colors hover:border-primary/40"
      onClick={() => setOpen((v) => !v)}
    >
      <CardContent className="space-y-1.5 px-4">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <DirectionBadge direction={m.direction} />
          <span className="max-w-32 truncate font-medium text-foreground/80" title={m.sender}>
            {who}
          </span>
          {m.direction === "in" && (
            <button
              className="text-[11px] text-muted-foreground hover:text-primary"
              title="设置备注名"
              onClick={(e) => {
                e.stopPropagation()
                void rename()
              }}
            >
              ✎
            </button>
          )}
          <span className={cn("ml-auto", failed ? "text-destructive" : "text-primary")}>
            {m.status === "replied" ? "✓" : failed ? "✗" : m.status}
          </span>
        </div>
        <p
          className={cn(
            "whitespace-pre-wrap break-words text-sm",
            !open && "line-clamp-3"
          )}
        >
          {m.text}
        </p>
        <div className="flex flex-wrap gap-x-3 text-[11px] text-muted-foreground">
          <span>#{m.record_id}{m.in_reply_to ? ` → #${m.in_reply_to}` : ""}</span>
          {m.created_at &&
            <span>{new Date(m.created_at).toLocaleTimeString("zh-CN", { hour12: false })}</span>}
          {m.duration_sec > 0 && <span>{m.duration_sec}s</span>}
          {m.detail && <span className="max-w-60 truncate">{m.detail}</span>}
        </div>
      </CardContent>
    </Card>
  )
}

export function MessageList({
  records,
  direction,
  onDirectionChange,
  onRenamed,
}: {
  records: MessageRecord[]
  direction: string
  onDirectionChange: (d: string) => void
  onRenamed?: () => void
}) {
  return (
    <div className="space-y-3">
      <Tabs value={direction} onValueChange={onDirectionChange}>
        <TabsList className="grid w-full grid-cols-3">
          <TabsTrigger value="">全部</TabsTrigger>
          <TabsTrigger value="in">⇙ 入站</TabsTrigger>
          <TabsTrigger value="out">⇗ 出站</TabsTrigger>
        </TabsList>
      </Tabs>
      {records.length === 0 ? (
        <p className="py-16 text-center text-sm text-muted-foreground">
          还没有消息记录
          <br />
          私聊机器人发一条试试
        </p>
      ) : (
        records.map((m) => <RecordCard key={m.record_id} m={m} onRename={onRenamed} />)
      )}
    </div>
  )
}
