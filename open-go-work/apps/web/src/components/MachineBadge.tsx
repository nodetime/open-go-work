/** 项目归属徽标与只读横幅(项目页头/树/详情共用):展示逻辑在 lib/machines 的纯函数。 */
import { Lock } from "lucide-react"
import {
  REMOTE_UNSUPPORTED_FEATURES,
  REMOTE_UNSUPPORTED_TEXT,
  projectBadge,
  projectLock,
  type MachineRef,
  type Tone,
} from "@/lib/machines"
import { cn } from "@/lib/utils"

const DOT: Record<Tone, string> = {
  ok: "bg-grow",
  warn: "bg-accent",
  bad: "bg-destructive",
  muted: "bg-muted-foreground/40",
}

/** 归属徽标:服务器 / 机器名 + 在线点。 */
export function MachineBadge({ machine, className }: { machine: MachineRef | null | undefined; className?: string }) {
  const badge = projectBadge(machine)
  return (
    <span
      title={machine?.reason || undefined}
      className={cn(
        "inline-flex max-w-32 shrink-0 items-center gap-1 rounded-full border border-border px-1.5 py-px text-[10px] text-muted-foreground",
        className,
      )}
    >
      <span className={cn("size-1.5 shrink-0 rounded-full", DOT[badge.tone])} />
      <span className="truncate">{badge.label}</span>
    </span>
  )
}

/** 不可用时的只读横幅(禁用对话/终端/写文件/git 的原因);远端可用项目只给不支持项说明。 */
export function MachineLockBanner({ machine }: { machine: MachineRef | null | undefined }) {
  const lock = projectLock(machine)
  if (!lock.remote) return null
  return (
    <div
      role="status"
      className={cn(
        "mb-1.5 flex items-start gap-1.5 rounded-lg px-3 py-2 text-[12px] leading-relaxed",
        lock.locked ? "bg-destructive/10 text-destructive" : "bg-muted text-muted-foreground",
      )}
    >
      {lock.locked && <Lock className="mt-0.5 size-3.5 shrink-0" strokeWidth={1.75} />}
      <span className="min-w-0 break-words">
        {lock.locked
          ? `${lock.reason}。对话、终端、文件写入与 git 操作已禁用。`
          : lock.notice || `${REMOTE_UNSUPPORTED_FEATURES.join("、")}:${REMOTE_UNSUPPORTED_TEXT}`}
        {lock.locked && ` ${REMOTE_UNSUPPORTED_FEATURES.join("、")}:${REMOTE_UNSUPPORTED_TEXT}`}
      </span>
    </div>
  )
}
